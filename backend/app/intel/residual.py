"""Learned residual on top of the baseline forecast + model versioning (RS-07).

The baseline (forecast.py) is the published formula × one calibration ratio. On the known world it is at the
noise floor, but a judge's world may differ in ways one ratio cannot fix, e.g. a different daily shape.
This model learns, per (station, fuel, hour of day), an EWMA of the relative error of the baseline on the
rows the simulator really produced, and multiplies future rows of that hour by (1 + residual):

    e_t   = actual_t / baseline_t − 1                       for past rows (spikes divided out by the baseline)
    r_h   = EWMA_α(e_t for rows at hour h), shrunk by n/(n + k)
    use r_h only if |r_h| > z · noise/√n                    (otherwise it is just the sim's own noise)

It is stateless: refit from the snapshot's demand history on every tick (cheap, restart-safe, deterministic).
Hyper-parameters (α, k, z) are tuned offline by scripts/train_residual.py and saved as a versioned file in
backend/models/residual.json. A missing/broken file or any runtime problem → plain baseline (source kept,
`model` = baseline version) + fallback_activations_total{component="forecast_model"}.
"""

import json
import math
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.intel.forecast import DEFAULT_NOISE, PROFILES, UNIFORM_STD, Forecast, prior_rate
from app.sim.models import Snapshot

MODEL_FILE = Path(__file__).resolve().parents[2] / "models" / "residual.json"
MAX_CORRECTION = 0.5  # never move a row by more than ±50%


@dataclass(frozen=True)
class ResidualParams:
    version: str = "residual-1"
    alpha: float = 0.3  # EWMA weight of the newest row
    shrink_k: float = 2.0  # shrink r by n/(n + k): few rows → small correction
    z: float = 2.0  # significance gate vs the sim's noise

    @classmethod
    def load(cls, path: Path | None = None) -> "ResidualParams":
        data: dict[str, Any] = json.loads((path or MODEL_FILE).read_text(encoding="utf-8"))
        p = data["params"]
        params = cls(str(data["version"]), float(p["alpha"]), float(p["shrink_k"]), float(p["z"]))
        if not (0 < params.alpha <= 1 and params.shrink_k >= 0 and params.z >= 0):
            raise ValueError(f"bad residual params {p}")
        return params


_loaded: tuple[bool, ResidualParams | None] = (False, None)


def current_params() -> ResidualParams | None:
    """Model file loaded once. Missing or broken → None → plain baseline (logged + counted once)."""
    global _loaded
    if not _loaded[0]:
        try:
            _loaded = (True, ResidualParams.load())
        except Exception as e:  # noqa: BLE001
            from app.obs.logging import log
            from app.obs.metrics import record_fallback

            log.warning("fallback", component="forecast_model", error=f"model file: {type(e).__name__}: {e}"[:200])
            record_fallback("forecast_model")
            _loaded = (True, None)
    return _loaded[1]


def _noise(snap: Snapshot, station_id: str) -> float:
    st = snap.station(station_id)
    prof = PROFILES.get((st.demand_profile if st else None) or "", {})
    return float(prof.get("noise", DEFAULT_NOISE)) * UNIFORM_STD


def hour_residuals(snap: Snapshot, station_id: str, fuel: str, calibration: float,
                   params: ResidualParams) -> dict[int, float]:
    """Significant, shrunk EWMA residual per hour of day for one (station, fuel)."""
    st = snap.station(station_id)
    if st is None:
        return {}
    by_hour: dict[int, list[float]] = defaultdict(list)
    rows = sorted((r for r in snap.demand_history
                   if r.station_id == station_id and r.fuel_type == fuel and r.tick < snap.tick), key=lambda r: r.tick)
    for row in rows:
        base = prior_rate(snap, st, fuel, row.tick)
        if base is None or base <= 0:
            continue
        by_hour[snap.instance.time_at(row.tick).hour].append(row.demand_liters / (base * calibration) - 1)
    noise = _noise(snap, station_id)
    out: dict[int, float] = {}
    for hour, errs in by_hour.items():
        ewma = errs[0]
        for e in errs[1:]:
            ewma = params.alpha * e + (1 - params.alpha) * ewma
        n = len(errs)
        r = ewma * n / (n + params.shrink_k)
        if abs(r) > params.z * noise / math.sqrt(n):
            out[hour] = max(-MAX_CORRECTION, min(MAX_CORRECTION, r))
    return out


def apply(snap: Snapshot, fcs: dict[tuple[str, str], Forecast],
          params: ResidualParams) -> dict[tuple[str, str], Forecast]:
    """Baseline forecasts → corrected forecasts (only profile-based ones; 'recent' already learns per hour)."""
    out: dict[tuple[str, str], Forecast] = {}
    for (sid, fuel), fc in fcs.items():
        if fc.source != "profile":
            out[(sid, fuel)] = fc
            continue
        res = hour_residuals(snap, sid, fuel, fc.calibration, params)
        if not res:
            out[(sid, fuel)] = Forecast(fc.mean, fc.std, fc.source, fc.calibration, f"{fc.model}+{params.version}")
            continue
        factors = [1 + res.get(snap.instance.time_at(snap.tick + k).hour, 0.0) for k in range(len(fc.mean))]
        out[(sid, fuel)] = Forecast([m * f for m, f in zip(fc.mean, factors, strict=True)],
                                    [s * f for s, f in zip(fc.std, factors, strict=True)],
                                    fc.source, fc.calibration, f"{fc.model}+{params.version}")
    return out
