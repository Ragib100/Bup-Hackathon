"""Greedy allocator (RS-04): most urgent (station, fuel) first, best feasible route, sized inside every
simulator 409 rule so the simulator never rejects us. The recommendation text/impact is built in recommend.py.

Route ranking: OPEN depot before CONSTRAINED, home region before cross-region backup, then fastest.
Depot status policy (ARCHITECTURE.md): OPEN = full dispatch cap · CONSTRAINED = shippable, 50% of the cap
(our caution: probes show the sim itself does not limit it, docs/results/sim-probes.md) · anything else = not
shippable. Quantity = min(refill to 85% at arrival, station headroom incl. in-transit, route max, depot stock −
reserve, dispatch left this tick), floored to 100 L; below 500 L is not worth a truck.
"""

import math
from dataclasses import dataclass, field
from typing import Any

from app.intel.forecast import Forecast
from app.intel.risk import Risk, inbound_by_tick
from app.sim.models import Depot, Route, Snapshot

MIN_QTY = 500.0
REFILL = "refill target"  # key of the refill limit in Option.limits
FILL_TARGET = 0.85  # refill up to 85% of capacity (headroom for forecast error; overflow on arrival is lost)
DEPOT_RESERVE = 0.05  # keep 5% of depot capacity per fuel for whoever needs it next
DISPATCH_SHARE = {"OPEN": 1.0, "CONSTRAINED": 0.5}  # anything else: not shippable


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


@dataclass
class Option:
    """One feasible way to ship to a (station, fuel) this tick."""

    route: Route
    depot: Depot
    quantity: float
    binding: str  # which limit decided the quantity
    limits: dict[str, float]
    cross_region: bool

    @property
    def constrained(self) -> bool:
        return self.depot.status != "OPEN"


@dataclass
class Budget:
    """What is still available this tick after the recommendations already planned."""

    stock: dict[str, dict[str, float]]  # depot → fuel → liters we may still send (stock − reserve)
    dispatch: dict[str, float]  # depot → liters still dispatchable this tick (under our policy)

    @classmethod
    def of(cls, snap: Snapshot) -> "Budget":
        pending: dict[str, float] = {d.id: 0.0 for d in snap.depots}
        for a in snap.allocations:  # the sim's cap counts PENDING only (IN_TRANSIT has left), probe B
            if a.status == "PENDING" and a.source_depot_id in pending:
                pending[a.source_depot_id] += a.quantity
        stock = {d.id: {f: inv - DEPOT_RESERVE * d.capacity.get(f, 0.0) for f, inv in d.inventory.items()}
                 for d in snap.depots}  # stock is taken at creation, so inventory already excludes PENDING (probe A)
        dispatch = {d.id: DISPATCH_SHARE.get(d.status, 0.0) * d.dispatch_capacity_per_tick - pending[d.id]
                    for d in snap.depots}
        return cls(stock, dispatch)

    def take(self, depot_id: str, fuel: str, qty: float) -> None:
        self.stock[depot_id][fuel] = self.stock[depot_id].get(fuel, 0.0) - qty
        self.dispatch[depot_id] -= qty


def shippable(depot: Depot | None) -> bool:
    return depot is not None and depot.status in DISPATCH_SHARE


def size(snap: Snapshot, risk: Risk, route: Route, depot: Depot, budget: Budget,
         fill_target: float = FILL_TARGET) -> tuple[float, str, dict[str, float]]:
    """Largest quantity that breaks no simulator rule and no policy. Returns (liters, binding limit, all limits)."""
    arrival_idx = min(route.transit_ticks, len(risk.projected) - 1) if risk.projected else 0
    level_at_arrival = risk.projected[arrival_idx] if risk.projected else risk.inventory
    limits = {
        REFILL: fill_target * risk.capacity - level_at_arrival,
        "station headroom": risk.capacity - risk.inventory - risk.inbound,  # DESTINATION_CAPACITY + overflow
        "route max shipment": route.max_shipment,  # ROUTE_CAPACITY_EXCEEDED
        "depot stock": budget.stock[depot.id].get(risk.fuel, 0.0),  # INSUFFICIENT_INVENTORY (+ reserve)
        "depot dispatch left": budget.dispatch[depot.id],  # DISPATCH_CAPACITY_EXCEEDED
    }
    binding = min(limits, key=lambda k: limits[k])
    return math.floor(max(limits[binding], 0.0) / 100) * 100, binding, limits


def options_for(snap: Snapshot, risk: Risk, budget: Budget, fill_target: float = FILL_TARGET) -> list[Option]:
    """Every feasible route for this (station, fuel), best first."""
    st = snap.station(risk.station_id)
    if st is None:
        return []
    out: list[Option] = []
    for rt in snap.routes:
        if rt.destination_station_id != st.id or rt.status != "AVAILABLE":
            continue
        dp = snap.depot(rt.source_depot_id)
        if dp is None or not shippable(dp) or risk.fuel not in dp.inventory:
            continue
        qty, binding, limits = size(snap, risk, rt, dp, budget, fill_target)
        if qty >= MIN_QTY:
            out.append(Option(rt, dp, qty, binding, limits, cross_region=dp.region_id != st.region_id))
    out.sort(key=lambda o: (o.constrained, o.cross_region, o.route.transit_ticks, -o.quantity))
    return out


def urgent(snap: Snapshot, risks: list[Risk]) -> list[Risk]:
    """Pairs that need fuel, most urgent first (only OPEN stations can receive: STATION_CLOSED)."""
    out = [r for r in risks if r.level != "ok" and (st := snap.station(r.station_id)) is not None
           and st.status == "OPEN"]
    out.sort(key=lambda r: (r.hours_to_stockout if r.hours_to_stockout is not None else math.inf, -r.p_stockout))
    return out


def plan(snap: Snapshot, risks: list[Risk], fcs: dict[tuple[str, str], Forecast],
         fill_target: float = FILL_TARGET) -> list[RecommendationIn]:
    """At most one recommendation per (station, fuel). Earlier (more urgent) picks use up depot stock and
    dispatch first, so the whole plan is feasible together, not just each shipment alone."""
    from app.intel.recommend import build  # recommend imports RecommendationIn from here

    budget = Budget.of(snap)
    inbound = inbound_by_tick(snap)
    recs: list[RecommendationIn] = []
    seen: set[tuple[str, str]] = set()
    for r in urgent(snap, risks):
        key = (r.station_id, r.fuel)
        fc = fcs.get(key)
        if key in seen or fc is None:
            continue
        opts = options_for(snap, r, budget, fill_target)
        if not opts:
            continue
        seen.add(key)
        best = opts[0]
        budget.take(best.depot.id, r.fuel, best.quantity)
        recs.append(build(snap, r, fc, best, opts[1:], inbound.get(key, {}), budget))
    return recs
