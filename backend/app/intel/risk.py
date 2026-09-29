"""Projected inventory, hours-to-stockout and stockout probability per (station, fuel)."""

import math
from collections import defaultdict
from dataclasses import dataclass

from app.intel.forecast import Forecast
from app.sim.models import ACTIVE_ALLOCATION, Snapshot


@dataclass
class Risk:
    station_id: str
    fuel: str
    inventory: float
    capacity: float
    inbound: float  # liters already on the way
    expected_demand: float  # over the horizon
    hours_to_stockout: float | None
    p_stockout: float
    level: str  # ok | watch | critical
    projected: list[float]


def _phi(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def inbound_by_tick(snap: Snapshot) -> dict[tuple[str, str], dict[int, float]]:
    out: dict[tuple[str, str], dict[int, float]] = defaultdict(lambda: defaultdict(float))
    for a in snap.allocations:
        if a.status in ACTIVE_ALLOCATION:
            out[(a.destination_station_id, a.fuel_type)][snap.arrival_tick(a)] += a.quantity
    return out


def evaluate(
    snap: Snapshot, station_id: str, fuel: str, fc: Forecast, arrivals: dict[int, float],
) -> Risk:
    st = snap.station(station_id)
    assert st is not None
    inv, cap = st.inventory.get(fuel, 0.0), st.capacity.get(fuel, 0.0)
    outage = st.status != "OPEN"  # no sales while in outage
    level_now, var, projected = inv, 0.0, []
    hts: float | None = None
    p_max = 0.0
    for k, (m, s) in enumerate(zip(fc.mean, fc.std, strict=True)):
        tick = snap.tick + 1 + k
        level_now += arrivals.get(tick, 0.0) - (0.0 if outage else m)
        var += 0.0 if outage else s * s
        projected.append(level_now)
        if hts is None and level_now <= 0:
            hts = (k + 1) * snap.instance.tick_minutes / 60
        sd = math.sqrt(var)
        p = (1.0 if level_now <= 0 else 0.0) if sd == 0 else _phi(-level_now / sd)
        p_max = max(p_max, p)
    if p_max >= 0.6 or (hts is not None and hts <= 3):
        level = "critical"
    elif p_max >= 0.2 or (cap > 0 and min(projected, default=inv) < 0.2 * cap):
        level = "watch"
    else:
        level = "ok"
    return Risk(
        station_id, fuel, inv, cap, sum(v for t, v in arrivals.items() if t > snap.tick),
        0.0 if outage else fc.total, hts, round(p_max, 4), level, projected,
    )


def assess_risk(snap: Snapshot, fcs: dict[tuple[str, str], Forecast]) -> list[Risk]:
    inbound = inbound_by_tick(snap)
    return [
        evaluate(snap, sid, fuel, fc, inbound.get((sid, fuel), {}))
        for (sid, fuel), fc in fcs.items()
    ]
