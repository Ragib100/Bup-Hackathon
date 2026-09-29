"""Offline forecast evaluation on recorded fixtures (RS-02; RS-07 reuses it to compare its model).

Replays every full state stored in a fixture (tests/fixtures/*.json, written by scripts/record_fixtures.py)
as a Snapshot, runs a forecaster, and scores it against the demand rows the simulator really produced next.
Pure apart from reading the fixture file.
"""

import json
import math
from collections import defaultdict
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from app.intel.forecast import Forecast, _profile_rate, forecast
from app.sim.models import Snapshot

Forecaster = Callable[[Snapshot, int], dict[tuple[str, str], Forecast]]
HISTORY_ROWS = 1200  # what the live client fetches from /v1/demand-history
BAND_Z = 1.28  # the UI draws mean ± 1.28 σ


def load(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def snapshots(fixture: dict[str, Any]) -> Iterator[Snapshot]:
    """One Snapshot per stored full state, with the demand history the live client would have had."""
    rows = sorted(fixture["demand_history"], key=lambda r: (r["tick"], r["station_id"], r["fuel_type"]))
    for state in fixture["states"]:
        tick = state["instance"]["tick"]
        history = [r for r in rows if r["tick"] < tick][-HISTORY_ROWS:]
        yield Snapshot.model_validate({**state, "demand_history": history})


@dataclass
class Score:
    errors: list[float] = field(default_factory=list)
    actuals: list[float] = field(default_factory=list)
    in_band: int = 0

    def add(self, pred: float, std: float, actual: float) -> None:
        self.errors.append(abs(actual - pred))
        self.actuals.append(actual)
        self.in_band += abs(actual - pred) <= BAND_Z * std

    @property
    def n(self) -> int:
        return len(self.errors)

    @property
    def mae(self) -> float:
        return sum(self.errors) / self.n if self.n else math.nan

    @property
    def mape(self) -> float:
        """Error relative to demand, in % (sum-based, so tiny night-time rows don't dominate)."""
        total = sum(self.actuals)
        return 100 * sum(self.errors) / total if total else math.nan

    @property
    def coverage(self) -> float:
        return self.in_band / self.n if self.n else math.nan


def evaluate(
    fixture: dict[str, Any],
    model: Forecaster = forecast,
    horizon: int = 32,
    ticks: range | None = None,
) -> dict[str, dict[str, Score]]:
    """Scores by profile (plus "all"), for the next row ("1-step") and the whole horizon ("horizon").
    `ticks` limits which recorded states are scored (e.g. around a spike)."""
    actual = {(r["station_id"], r["fuel_type"], r["tick"]): r["demand_liters"] for r in fixture["demand_history"]}
    out: dict[str, dict[str, Score]] = defaultdict(lambda: {"1-step": Score(), "horizon": Score()})
    for snap in snapshots(fixture):
        if ticks is not None and snap.tick not in ticks:
            continue
        profile = {s.id: s.demand_profile or "?" for s in snap.stations}
        for (sid, fuel), fc in model(snap, horizon).items():
            for k, (mean, std) in enumerate(zip(fc.mean, fc.std, strict=True)):
                real = actual.get((sid, fuel, snap.tick + k))
                if real is None:
                    continue
                for group in (profile.get(sid, "?"), "all"):
                    out[group]["horizon"].add(mean, std, real)
                    if k == 0:
                        out[group]["1-step"].add(mean, std, real)
    return dict(out)


# --- reference models (for comparison only) ------------------------------------------------------
def persistence(snap: Snapshot, horizon: int) -> dict[tuple[str, str], Forecast]:
    """Repeat the last observed row."""
    last: dict[tuple[str, str], float] = {}
    for row in sorted(snap.demand_history, key=lambda r: r.tick):
        last[(row.station_id, row.fuel_type)] = row.demand_liters
    return {k: Forecast([v] * horizon, [0.0] * horizon, "recent") for k, v in last.items()}


def naive_formula(snap: Snapshot, horizon: int) -> dict[tuple[str, str], Forecast]:
    """Published formula × the station's current multiplier, starting one row late (row T+1): the old
    model's timing, blind to scheduled events."""
    out: dict[tuple[str, str], Forecast] = {}
    for st in snap.stations:
        for fuel in st.capacity:
            mean = [
                (_profile_rate(snap, st, fuel, t) or 0.0) * st.demand_multiplier
                for t in range(snap.tick + 1, snap.tick + 1 + horizon)
            ]
            out[(st.id, fuel)] = Forecast(mean, [m * 0.1 for m in mean], "profile")
    return out


def snapshot_at(fixture: dict[str, Any], tick: int) -> Snapshot:
    """Snapshot for ANY recorded tick: the last full state before it, advanced with that tick's light record
    (station status, multiplier, inventory; depot inventory) and the demand rows produced so far."""
    base = max((s for s in fixture["states"] if s["instance"]["tick"] <= tick), key=lambda s: s["instance"]["tick"])
    light = next(t for t in fixture["ticks"] if t["tick"] == tick)
    state = json.loads(json.dumps(base))  # deep copy
    inst = state["instance"]
    minutes = (tick - inst["tick"]) * inst.get("tick_minutes", 15)
    inst["sim_time"] = (datetime.fromisoformat(inst["sim_time"]) + timedelta(minutes=minutes)).isoformat()
    inst["tick"] = tick
    for st in state["stations"]:
        st.update(light["stations"].get(st["id"], {}))
    for d in state["depots"]:
        d.update(light.get("depots", {}).get(d["id"], {}))
    state["metrics"] = light.get("metrics", state["metrics"])
    rows = sorted(fixture["demand_history"], key=lambda r: (r["tick"], r["station_id"], r["fuel_type"]))
    state["demand_history"] = [r for r in rows if r["tick"] < tick][-HISTORY_ROWS:]
    return Snapshot.model_validate(state)
