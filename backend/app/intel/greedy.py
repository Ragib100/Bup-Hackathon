"""Greedy allocator: most urgent (station, fuel) first, cheapest feasible route.
Sizes every shipment inside all simulator 409 rules so the simulator never rejects us."""

import math
from dataclasses import dataclass, field
from typing import Any

from app.intel.forecast import Forecast
from app.intel.risk import Risk, evaluate, inbound_by_tick
from app.sim.models import Route, Snapshot

MIN_QTY = 500.0
FILL_TARGET = 0.9  # refill up to 90% of capacity
SHIPPABLE_DEPOT = {"OPEN", "CONSTRAINED"}


@dataclass
class RecommendationIn:
    station_id: str
    depot_id: str
    route_id: str
    fuel: str
    quantity: float
    reason: str
    signals: list[dict[str, Any]]
    constraints: list[str]
    impact: dict[str, float | None]
    confidence: float
    alternatives: list[dict[str, Any]] = field(default_factory=list)
    engine: str = "greedy"
    binding: str = ""
    transit_ticks: int = 0


def _size(
    snap: Snapshot, risk: Risk, route: Route, depot_left: dict[str, dict[str, float]],
    dispatch_left: dict[str, float],
) -> tuple[float, str]:
    arrival_idx = min(route.transit_ticks, len(risk.projected) - 1)
    limits = {
        "station headroom": risk.capacity - risk.inventory - risk.inbound,
        "refill target": FILL_TARGET * risk.capacity - risk.projected[arrival_idx],
        "route max shipment": route.max_shipment,
        "depot stock": depot_left[route.source_depot_id].get(risk.fuel, 0.0),
        "depot dispatch left": dispatch_left[route.source_depot_id],
    }
    binding = min(limits, key=lambda k: limits[k])
    return math.floor(max(limits[binding], 0.0) / 100) * 100, binding


def _confidence(snap: Snapshot, fc: Forecast) -> float:
    rel = math.sqrt(sum(s * s for s in fc.std)) / fc.total if fc.total > 0 else 1.0
    c = 0.95 - rel - (0.25 if snap.stale else 0.0) - (0.15 if fc.source != "profile" else 0.0)
    return round(min(max(c, 0.2), 0.95), 2)


def plan(snap: Snapshot, risks: list[Risk], fcs: dict[tuple[str, str], Forecast]) -> list[RecommendationIn]:
    depot_left = {d.id: dict(d.inventory) for d in snap.depots}
    pending = {d.id: 0.0 for d in snap.depots}
    for a in snap.allocations:
        if a.status == "PENDING" and a.source_depot_id in pending:
            pending[a.source_depot_id] += a.quantity
    dispatch_left = {d.id: d.dispatch_capacity_per_tick - pending[d.id] for d in snap.depots}
    inbound = inbound_by_tick(snap)

    urgent = [
        r for r in risks
        if r.level != "ok" and (st := snap.station(r.station_id)) is not None and st.status == "OPEN"
    ]
    urgent.sort(key=lambda r: (r.hours_to_stockout or math.inf, -r.p_stockout))

    recs: list[RecommendationIn] = []
    for r in urgent:
        routes = sorted(
            (
                rt for rt in snap.routes
                if rt.destination_station_id == r.station_id and rt.status == "AVAILABLE"
                and (d := snap.depot(rt.source_depot_id)) is not None and d.status in SHIPPABLE_DEPOT
            ),
            key=lambda rt: rt.transit_ticks,
        )
        options = [(rt, *_size(snap, r, rt, depot_left, dispatch_left)) for rt in routes]
        options = [o for o in options if o[1] >= MIN_QTY]
        if not options:
            continue
        route, qty, binding = options[0]
        depot_left[route.source_depot_id][r.fuel] -= qty
        dispatch_left[route.source_depot_id] -= qty

        fc = fcs[(r.station_id, r.fuel)]
        arrivals = dict(inbound.get((r.station_id, r.fuel), {}))
        eta = snap.tick + 1 + route.transit_ticks
        arrivals[eta] = arrivals.get(eta, 0.0) + qty
        after = evaluate(snap, r.station_id, r.fuel, fc, arrivals)
        st = snap.station(r.station_id)
        hours = r.hours_to_stockout
        horizon_h = len(fc.mean) * snap.instance.tick_minutes / 60
        recs.append(RecommendationIn(
            station_id=r.station_id, depot_id=route.source_depot_id, route_id=route.id, fuel=r.fuel,
            quantity=qty,
            reason=(f"{r.fuel.title()} stockout in {hours:.1f}h" if hours is not None
                    else f"{r.fuel.title()} stockout risk {r.p_stockout:.0%} within {horizon_h:.0f}h"),
            signals=[
                {"name": "Current inventory", "value": round(r.inventory), "unit": "L"},
                {"name": "Capacity used", "value": round(100 * r.inventory / r.capacity) if r.capacity else 0,
                 "unit": "%"},
                {"name": f"Expected demand next {horizon_h:.0f}h", "value": round(r.expected_demand), "unit": "L"},
                {"name": "Already in transit", "value": round(r.inbound), "unit": "L"},
                {"name": "Demand multiplier", "value": st.demand_multiplier if st else 1.0},
                {"name": "Forecast calibration", "value": round(fc.calibration, 2)},
            ],
            constraints=[
                f"route max shipment {route.max_shipment:.0f} L",
                f"transit {route.transit_ticks} ticks",
                f"depot {r.fuel} stock left {depot_left[route.source_depot_id][r.fuel]:.0f} L",
                f"depot dispatch left this tick {dispatch_left[route.source_depot_id]:.0f} L",
                f"limited by: {binding}",
            ],
            impact={"risk_before": r.p_stockout, "risk_after": after.p_stockout,
                    "hours_before": r.hours_to_stockout, "hours_after": after.hours_to_stockout},
            confidence=_confidence(snap, fc),
            alternatives=[
                {"depot_id": rt.source_depot_id, "route_id": rt.id, "quantity": q,
                 "note": f"transit {rt.transit_ticks} ticks, limited by {b}"}
                for rt, q, b in options[1:3]
            ],
            binding=binding, transit_ticks=route.transit_ticks,
        ))
    return recs
