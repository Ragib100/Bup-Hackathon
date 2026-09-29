"""Demand forecast per (station, fuel) for the next `horizon` ticks.

Prior: the published demand profiles (docs/SIMULATOR.md). Then calibrated with the ratio of
recently observed demand to what the prior predicted, so spikes and unknown worlds are picked
up from data. Unknown profile/fuel → flat recent average (judge rule: never depend on the prior).
"""

from collections import defaultdict
from dataclasses import dataclass

from app.sim.models import Snapshot, Station

# liters per simulated day and noise, by demand_profile (prior only)
PROFILES: dict[str, dict[str, float]] = {
    "urban_high": {"DIESEL": 8500, "PETROL": 10500, "OCTANE": 5600, "noise": 0.10},
    "industrial": {"DIESEL": 14000, "PETROL": 4500, "OCTANE": 2200, "noise": 0.08},
    "highway": {"DIESEL": 10500, "PETROL": 11000, "OCTANE": 6200, "noise": 0.12},
    "regional": {"DIESEL": 7200, "PETROL": 7600, "OCTANE": 3600, "noise": 0.10},
}
DEFAULT_NOISE = 0.12
CALIBRATION_TICKS = 8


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


@dataclass
class Forecast:
    mean: list[float]  # liters per tick, index 0 = next tick
    std: list[float]
    source: str  # "profile" | "recent" | "none"
    calibration: float = 1.0

    @property
    def total(self) -> float:
        return sum(self.mean)


def prior_rate(snap: Snapshot, st: Station, fuel: str, tick: int) -> float | None:
    prof = PROFILES.get(st.demand_profile or "")
    if prof is None or fuel not in prof:
        return None
    per_tick = prof[fuel] * snap.instance.tick_minutes / 1440
    hour = snap.instance.time_at(tick).hour
    factor = hour_factor(st.demand_profile or "", hour)
    return per_tick * factor * snap.region_factor(st.region_id) * st.demand_multiplier


def forecast(snap: Snapshot, horizon: int = 32) -> dict[tuple[str, str], Forecast]:
    hist: dict[tuple[str, str], list[tuple[int, float]]] = defaultdict(list)
    for row in snap.demand_history:
        hist[(row.station_id, row.fuel_type)].append((row.tick, row.demand_liters))

    out: dict[tuple[str, str], Forecast] = {}
    future = range(snap.tick + 1, snap.tick + 1 + horizon)
    for st in snap.stations:
        noise = PROFILES.get(st.demand_profile or "", {}).get("noise", DEFAULT_NOISE)
        for fuel in st.capacity:
            recent = sorted(hist.get((st.id, fuel), []))[-CALIBRATION_TICKS:]
            prior_now = prior_rate(snap, st, fuel, snap.tick)
            if prior_now is not None:
                predicted = sum(prior_rate(snap, st, fuel, t) or 0.0 for t, _ in recent)
                observed = sum(d for _, d in recent)
                calib = min(max(observed / predicted, 0.5), 2.0) if len(recent) >= 3 and predicted > 0 else 1.0
                mean = [(prior_rate(snap, st, fuel, t) or 0.0) * calib for t in future]
                out[(st.id, fuel)] = Forecast(mean, [m * noise for m in mean], "profile", calib)
            elif recent:
                avg = sum(d for _, d in recent) / len(recent)
                out[(st.id, fuel)] = Forecast([avg] * horizon, [avg * 0.25] * horizon, "recent")
            else:
                out[(st.id, fuel)] = Forecast([0.0] * horizon, [0.0] * horizon, "none")
    return out
