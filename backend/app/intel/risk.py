"""Stockout risk per (station, fuel) and supply cover per (depot, fuel) (RS-03).

Station timing (see forecast.py): at sim tick T the next step consumes demand row T. `projected[k]` is the
inventory at tick T+k+1, after row T+k.
- Inventory never goes below 0 (the sim serves min(demand, stock)); the shortfall is counted as `unmet`.
- A shipment with arrival tick A reaches the station after row A is consumed (visible from tick A+1),
  measured by scripts/probe_sim.py (docs/results/sim-probes.md, probe A).
- Outage: no sales while a station_outage event covers the row (or for the whole horizon if the station
  is OUTAGE and no event explains it).
- p_stockout: P(stock runs out within the horizon) with a normal approximation of the summed forecast noise.
Levels: critical if p ≥ 0.6 or empty within 3 h · watch if p ≥ 0.2 or it drops under 20 % of capacity · else ok.
"""

import math
from collections import defaultdict
from dataclasses import dataclass

from app.intel.forecast import Forecast, forecast
from app.sim.models import ACTIVE_ALLOCATION, Snapshot, Station

CRITICAL_P, WATCH_P = 0.6, 0.2
CRITICAL_HOURS = 3.0
WATCH_FILL = 0.2
DEPOT_HORIZON_TICKS = 96  # depot cover looks one sim day ahead
DEPOT_CRITICAL_COVER, DEPOT_WATCH_COVER = 1.0, 1.5


@dataclass
class Risk:
    station_id: str
    fuel: str
    inventory: float
    capacity: float
    inbound: float  # liters already on the way (PENDING + IN_TRANSIT)
    expected_demand: float  # over the horizon, 0 while in outage
    hours_to_stockout: float | None
    p_stockout: float
    level: str  # ok | watch | critical
    projected: list[float]  # inventory at ticks T+1 .. T+horizon
    unmet: float = 0.0  # expected liters not served over the horizon


@dataclass
class DepotRisk:
    depot_id: str
    fuel: str
    inventory: float
    capacity: float
    arrivals: float  # supply due within the depot horizon (SCHEDULED + DELAYED)
    delayed: float  # of which DELAYED
    next_arrival_tick: int | None
    need: float  # what the stations served by this depot will need shipped in that time
    cover: float | None  # (inventory + arrivals) / need; None when nothing is needed
    overflow: float  # liters an arrival would push above capacity (the sim throws them away)
    level: str


def _phi(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def inbound_by_tick(snap: Snapshot) -> dict[tuple[str, str], dict[int, float]]:
    out: dict[tuple[str, str], dict[int, float]] = defaultdict(lambda: defaultdict(float))
    for a in snap.allocations:
        if a.status in ACTIVE_ALLOCATION:
            out[(a.destination_station_id, a.fuel_type)][snap.arrival_tick(a)] += a.quantity
    return out


def outage_rows(snap: Snapshot, st: Station, horizon: int) -> set[int]:
    """Demand rows (T .. T+horizon-1) during which the station sells nothing."""
    rows: set[int] = set()
    explained = False
    for ev in snap.events:
        if ev.type != "station_outage" or ev.end_tick is None:
            continue
        ids = ev.parameters.get("station_ids")
        ids = [str(i) for i in ids] if isinstance(ids, list) else []
        if ids and st.id not in ids:
            continue
        rows.update(range(max(ev.start_tick, snap.tick), ev.end_tick + 1))
        explained = explained or ev.start_tick <= snap.tick - 1 <= ev.end_tick
    if st.status != "OPEN" and not explained:
        rows.update(range(snap.tick, snap.tick + horizon))  # closed for a reason we can't see: assume all
    return rows


def evaluate(snap: Snapshot, station_id: str, fuel: str, fc: Forecast, arrivals: dict[int, float]) -> Risk:
    """Risk for one (station, fuel) given its forecast and the liters arriving per tick."""
    st = snap.station(station_id)
    assert st is not None
    inv, cap = st.inventory.get(fuel, 0.0), st.capacity.get(fuel, 0.0)
    closed = outage_rows(snap, st, len(fc.mean))
    level_now, var, unmet, demand = inv, 0.0, 0.0, 0.0
    projected: list[float] = []
    hts: float | None = 0.0 if inv <= 0 else None
    p_max = 1.0 if inv <= 0 else 0.0
    for k, (m, s) in enumerate(zip(fc.mean, fc.std, strict=True)):
        row = snap.tick + k
        if row not in closed:
            demand += m
            var += s * s
            after = level_now - m
            if after < 0:
                unmet += -after
                if hts is None:
                    hts = (k + (level_now / m if m > 0 else 0)) * snap.instance.tick_minutes / 60
            sd = math.sqrt(var)
            p_max = max(p_max, (1.0 if after <= 0 else 0.0) if sd == 0 else _phi(-after / sd))
            level_now = max(after, 0.0)
        level_now += arrivals.get(row, 0.0)  # arrival tick A lands after row A (sim-probes.md A)
        projected.append(level_now)

    if p_max >= CRITICAL_P or (hts is not None and hts <= CRITICAL_HOURS):
        level = "critical"
    elif p_max >= WATCH_P or (cap > 0 and min(projected, default=inv) < WATCH_FILL * cap):
        level = "watch"
    else:
        level = "ok"
    inbound = sum(v for t, v in arrivals.items() if t > snap.tick)
    return Risk(station_id, fuel, inv, cap, inbound, demand, hts, round(p_max, 4), level, projected, round(unmet, 1))


def assess_risk(snap: Snapshot, fcs: dict[tuple[str, str], Forecast]) -> list[Risk]:
    inbound = inbound_by_tick(snap)
    return [evaluate(snap, sid, fuel, fc, inbound.get((sid, fuel), {})) for (sid, fuel), fc in fcs.items()]


def assess_depot_risk(snap: Snapshot, horizon: int = DEPOT_HORIZON_TICKS) -> list[DepotRisk]:
    """Can each depot cover what its stations will need over the next `horizon` ticks?

    Need = per station, forecast demand − current stock − inbound (never below 0). A station served by
    several depots is assigned to the depot in its own region (cross-region routes are backups);
    if no depot shares its region, it's split evenly across the depots that route to it.
    """
    fcs = forecast(snap, horizon)
    inbound = inbound_by_tick(snap)
    serving: dict[str, list[str]] = defaultdict(list)  # station -> depots that can ship to it
    for r in snap.routes:
        if r.destination_station_id not in serving or r.source_depot_id not in serving[r.destination_station_id]:
            serving[r.destination_station_id].append(r.source_depot_id)
    region = {d.id: d.region_id for d in snap.depots}

    need: dict[tuple[str, str], float] = defaultdict(float)
    for st in snap.stations:
        depots = serving.get(st.id, [])
        home = [dep for dep in depots if region.get(dep) == st.region_id] or depots
        if not home:
            continue
        closed = outage_rows(snap, st, horizon)
        for fuel in st.capacity:
            fc = fcs.get((st.id, fuel))
            if fc is None:
                continue
            demand = sum(m for k, m in enumerate(fc.mean) if snap.tick + k not in closed)
            coming = sum(v for t, v in inbound.get((st.id, fuel), {}).items() if t > snap.tick)
            short = max(demand - st.inventory.get(fuel, 0.0) - coming, 0.0)
            for dep in home:
                need[(dep, fuel)] += short / len(home)

    out: list[DepotRisk] = []
    end = snap.tick + horizon
    for d in snap.depots:
        for fuel, inv in d.inventory.items():
            due = [
                a
                for a in snap.supply_arrivals
                if a.depot_id == d.id and a.fuel_type == fuel and a.status != "ARRIVED" and a.planned_tick <= end
            ]
            arrivals = sum(a.quantity for a in due)
            delayed = sum(a.quantity for a in due if a.status == "DELAYED")
            cap = d.capacity.get(fuel, 0.0)
            n = need[(d.id, fuel)]
            cover = (inv + arrivals) / n if n > 0 else None
            first = min(due, key=lambda a: a.planned_tick, default=None)
            overflow = max(inv + first.quantity - cap, 0.0) if first else 0.0
            if cover is not None and cover < DEPOT_CRITICAL_COVER:
                level = "critical"
            elif cover is not None and cover < DEPOT_WATCH_COVER:
                level = "watch"
            else:
                level = "ok"
            out.append(
                DepotRisk(
                    d.id,
                    fuel,
                    inv,
                    cap,
                    arrivals,
                    delayed,
                    first.planned_tick if first else None,
                    round(n, 1),
                    round(cover, 3) if cover is not None else None,
                    overflow,
                    level,
                )
            )
    return out
