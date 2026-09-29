"""Demand forecast per (station, fuel) for the next `horizon` demand rows (RS-02).

Timing, verified on the fixtures (docs/results/data-notes.md): at sim tick T the station inventory already
reflects demand rows < T, and the next step consumes row T. So `mean[0]` is row T and `mean[k]` is row T+k;
risk.py subtracts mean[k] to get the inventory at tick T+k+1.

source="profile": published profile × hour factor × region factor × base multiplier × demand_spike events
  (read from /v1/events, [start_tick, end_tick] inclusive, so a scheduled spike is forecast before it starts),
  times a calibration ratio learned from recent rows. Noise is uniform ±n, so std per row = mean × n/√3.
source="recent": unknown profile or fuel (judge rule: never depend on the prior). Mean demand per hour of
  day learned from history, with the spread observed in that history.
source="none": no prior and no history yet.
"""

import math
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from app.sim.models import SimEvent, Snapshot, Station

# liters per simulated day and noise level (uniform ±n), by demand_profile. Prior only.
PROFILES: dict[str, dict[str, float]] = {
    "urban_high": {"DIESEL": 8500, "PETROL": 10500, "OCTANE": 5600, "noise": 0.10},
    "industrial": {"DIESEL": 14000, "PETROL": 4500, "OCTANE": 2200, "noise": 0.08},
    "highway": {"DIESEL": 10500, "PETROL": 11000, "OCTANE": 6200, "noise": 0.12},
    "regional": {"DIESEL": 7200, "PETROL": 7600, "OCTANE": 3600, "noise": 0.10},
}
DEFAULT_NOISE = 0.12
UNIFORM_STD = 1 / math.sqrt(3)  # std of uniform noise on [-n, n] is n/√3
CALIBRATION_TICKS = 16  # recent rows per (station, fuel) used to calibrate the prior (4 sim hours)
MIN_CALIBRATION_ROWS = 4
CALIBRATION_RANGE = (0.5, 2.0)
RECENT_DEFAULT_CV = 0.25  # spread assumed for the history fallback until there is enough data
SPIKE_DEFAULT_MULT = 1.5  # simulator default for demand_spike.multiplier
VERSION = "baseline-2"


@dataclass
class Forecast:
    mean: list[float]  # liters per demand row, index 0 = row T (the next one the sim produces)
    std: list[float]
    source: str  # "profile" | "recent" | "none"
    calibration: float = 1.0
    model: str = VERSION  # model version that produced it ("baseline-2" or "baseline-2+residual-1", RS-07)

    @property
    def total(self) -> float:
        return sum(self.mean)


def hour_factor(profile: str, hour: int) -> float:
    if profile == "industrial":
        return 1.55 if 6 <= hour <= 17 else 0.45
    if profile == "highway":
        return 1.35 if 6 <= hour <= 9 or 16 <= hour <= 20 else 0.75
    if profile == "urban_high":
        return 1.45 if 7 <= hour <= 9 or 16 <= hour <= 20 else 0.70
    if profile == "regional":
        return 1.25 if 7 <= hour <= 20 else 0.65
    return 1.0


# --- demand_spike events -------------------------------------------------------------------------
def _ids(params: dict[str, Any], key: str) -> list[str]:
    value = params.get(key)
    return [str(v) for v in value] if isinstance(value, list) else []


def _spike(ev: SimEvent, st: Station) -> tuple[int, int, float] | None:
    """(first row, last row, multiplier) if this event multiplies the station's demand."""
    if ev.type != "demand_spike" or ev.end_tick is None:
        return None
    stations, regions = _ids(ev.parameters, "station_ids"), _ids(ev.parameters, "region_ids")
    if (stations or regions) and st.id not in stations and st.region_id not in regions:
        return None  # empty filters mean "every station"
    try:
        mult = float(ev.parameters.get("multiplier", SPIKE_DEFAULT_MULT))
    except (TypeError, ValueError):
        return None
    return (ev.start_tick, ev.end_tick, mult) if mult > 0 else None


def spike_windows(snap: Snapshot, st: Station) -> list[tuple[int, int, float]]:
    return [w for ev in snap.events if (w := _spike(ev, st)) is not None]


def event_multiplier(windows: list[tuple[int, int, float]], tick: int) -> float:
    return math.prod(m for start, end, m in windows if start <= tick <= end)


def base_multiplier(snap: Snapshot, st: Station, windows: list[tuple[int, int, float]]) -> float:
    """station.demand_multiplier without the spikes in it. At tick T it describes row T-1 (one-tick lag)."""
    active = event_multiplier(windows, snap.tick - 1)
    return st.demand_multiplier / active if active > 0 else st.demand_multiplier


# --- prior ---------------------------------------------------------------------------------------
def _profile_rate(snap: Snapshot, st: Station, fuel: str, tick: int) -> float | None:
    """Profile × hour × region, no multipliers. None if the profile or fuel is unknown."""
    prof = PROFILES.get(st.demand_profile or "")
    if prof is None or fuel not in prof:
        return None
    per_tick = prof[fuel] * snap.instance.tick_minutes / 1440
    hour = snap.instance.time_at(tick).hour
    return per_tick * hour_factor(st.demand_profile or "", hour) * snap.region_factor(st.region_id)


def prior_rate(snap: Snapshot, st: Station, fuel: str, tick: int) -> float | None:
    """Expected demand of row `tick` from the published formula, including base and event multipliers."""
    rate = _profile_rate(snap, st, fuel, tick)
    if rate is None:
        return None
    windows = spike_windows(snap, st)
    return rate * base_multiplier(snap, st, windows) * event_multiplier(windows, tick)


# --- forecast ------------------------------------------------------------------------------------
def _profile_forecast(
    snap: Snapshot,
    st: Station,
    fuel: str,
    rows: list[tuple[int, float]],
    future: range,
    windows: list[tuple[int, int, float]],
    base: float,
) -> Forecast:
    def expected(tick: int) -> float:
        return (_profile_rate(snap, st, fuel, tick) or 0.0) * base * event_multiplier(windows, tick)

    noise = PROFILES[st.demand_profile or ""].get("noise", DEFAULT_NOISE)
    recent = rows[-CALIBRATION_TICKS:]
    predicted = sum(expected(t) for t, _ in recent)
    calib = 1.0
    if len(recent) >= MIN_CALIBRATION_ROWS and predicted > 0:
        ratio = sum(d for _, d in recent) / predicted
        # Only trust the ratio when it's beyond what the sim's own noise explains (2 standard errors);
        # otherwise calibrating just chases noise. A different world (judges' sim) still gets corrected.
        if abs(ratio - 1) > 2 * noise * UNIFORM_STD / math.sqrt(len(recent)):
            calib = min(max(ratio, CALIBRATION_RANGE[0]), CALIBRATION_RANGE[1])
    mean = [expected(t) * calib for t in future]
    return Forecast(mean, [m * noise * UNIFORM_STD for m in mean], "profile", calib)


def _recent_forecast(
    snap: Snapshot,
    rows: list[tuple[int, float]],
    future: range,
    windows: list[tuple[int, int, float]],
) -> Forecast:
    """Mean demand per hour of day from history, spikes divided out, then re-applied to the future."""
    by_hour: dict[int, list[float]] = defaultdict(list)
    for t, d in rows:
        by_hour[snap.instance.time_at(t).hour].append(d / (event_multiplier(windows, t) or 1.0))
    recent = [d / (event_multiplier(windows, t) or 1.0) for t, d in rows[-CALIBRATION_TICKS:]]
    fallback = sum(recent) / len(recent)
    rate = {h: sum(v) / len(v) for h, v in by_hour.items()}

    residuals = [d / rate[h] - 1 for h, v in by_hour.items() if rate[h] > 0 and len(v) > 1 for d in v]
    cv = RECENT_DEFAULT_CV
    if len(residuals) >= 8:
        cv = min(max(math.sqrt(sum(r * r for r in residuals) / len(residuals)), 0.05), 0.5)

    mean = [rate.get(snap.instance.time_at(t).hour, fallback) * event_multiplier(windows, t) for t in future]
    return Forecast(mean, [m * cv for m in mean], "recent")


def forecast(snap: Snapshot, horizon: int = 32) -> dict[tuple[str, str], Forecast]:
    """Baseline + learned residual (RS-07). Any residual problem → the plain baseline, counted as a fallback."""
    from app.intel import residual  # residual builds on this module

    fcs = baseline_forecast(snap, horizon)
    params = residual.current_params()
    if params is None:
        return fcs
    try:
        return residual.apply(snap, fcs, params)
    except Exception as e:  # noqa: BLE001 - the forecast must never fail because of the model
        from app.obs.logging import log
        from app.obs.metrics import record_fallback

        log.warning("fallback", component="forecast_model", error=f"{type(e).__name__}: {e}"[:200])
        record_fallback("forecast_model")
        return fcs


def baseline_forecast(snap: Snapshot, horizon: int = 32) -> dict[tuple[str, str], Forecast]:
    hist: dict[tuple[str, str], list[tuple[int, float]]] = defaultdict(list)
    for row in snap.demand_history:
        if row.tick < snap.tick:  # rows ≥ T can't exist yet; ignore them if a sim ever sends them
            hist[(row.station_id, row.fuel_type)].append((row.tick, row.demand_liters))

    out: dict[tuple[str, str], Forecast] = {}
    future = range(snap.tick, snap.tick + horizon)
    for st in snap.stations:
        windows = spike_windows(snap, st)
        base = base_multiplier(snap, st, windows)
        for fuel in st.capacity:
            rows = sorted(hist.get((st.id, fuel), []))
            if _profile_rate(snap, st, fuel, snap.tick) is not None:
                out[(st.id, fuel)] = _profile_forecast(snap, st, fuel, rows, future, windows, base)
            elif rows:
                out[(st.id, fuel)] = _recent_forecast(snap, rows, future, windows)
            else:
                out[(st.id, fuel)] = Forecast([0.0] * horizon, [0.0] * horizon, "none")
    return out
