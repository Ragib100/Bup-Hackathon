"""Recommendation builder (RS-04): turns the greedy pick into a RecommendationIn with reason, signals,
constraints, impact (risk re-run with the shipment added), confidence and 2 alternatives. Pure function."""

import math
from typing import Any

from app.intel.forecast import Forecast
from app.intel.greedy import MIN_QTY, Budget, Option, RecommendationIn
from app.intel.risk import Risk, evaluate
from app.sim.models import Snapshot

STALE_PENALTY = 0.25
PRIOR_PENALTY = 0.15  # forecast not from the known profile (learned / no data): less certain
CONSTRAINED_PENALTY = 0.05  # depot flagged by the sim: dispatch may slip


def eta_tick(snap: Snapshot, transit_ticks: int) -> int:
    """Same convention as Snapshot.arrival_tick for a new PENDING allocation: departs now, lands after row T+transit."""
    return snap.tick + transit_ticks


def with_shipment(snap: Snapshot, risk: Risk, fc: Forecast, inbound: dict[int, float], transit: int,
                  qty: float) -> Risk:
    arrivals = dict(inbound)
    eta = eta_tick(snap, transit)
    arrivals[eta] = arrivals.get(eta, 0.0) + qty
    return evaluate(snap, risk.station_id, risk.fuel, fc, arrivals)


def confidence(snap: Snapshot, fc: Forecast, constrained: bool) -> float:
    """1 − relative forecast uncertainty over the horizon, minus penalties for stale data, a weaker forecast
    source and a constrained depot. Clamped to [0.2, 0.95]."""
    rel = math.sqrt(sum(s * s for s in fc.std)) / fc.total if fc.total > 0 else 1.0
    c = 0.95 - rel
    c -= STALE_PENALTY if snap.stale else 0.0
    c -= PRIOR_PENALTY if fc.source != "profile" else 0.0
    c -= CONSTRAINED_PENALTY if constrained else 0.0
    return round(min(max(c, 0.2), 0.95), 2)


def _alternatives(snap: Snapshot, risk: Risk, fc: Forecast, best: Option, others: list[Option],
                  inbound: dict[int, float]) -> list[dict[str, Any]]:
    """Always 2: other routes first, then a smaller shipment, then shipping a tick later, then waiting.
    Route alternatives carry depot_id/route_id/quantity so the decision service can fall back to them."""
    alts: list[dict[str, Any]] = []
    for o in others[:2]:
        after = with_shipment(snap, risk, fc, inbound, o.route.transit_ticks, o.quantity)
        tags = [f"transit {o.route.transit_ticks} ticks", f"limited by {o.binding}"]
        if o.cross_region:
            tags.append("cross-region backup")
        if o.constrained:
            tags.append("depot constrained")
        alts.append({"kind": "route", "depot_id": o.depot.id, "route_id": o.route.id, "quantity": o.quantity,
                     "risk_after": after.p_stockout, "hours_after": after.hours_to_stockout, "note": ", ".join(tags)})
    half = math.floor(best.quantity / 2 / 100) * 100
    if len(alts) < 2 and half >= MIN_QTY:
        after = with_shipment(snap, risk, fc, inbound, best.route.transit_ticks, half)
        alts.append({"kind": "partial", "depot_id": best.depot.id, "route_id": best.route.id, "quantity": half,
                     "risk_after": after.p_stockout, "hours_after": after.hours_to_stockout,
                     "note": "ship half now, keep depot stock for other stations"})
    if len(alts) < 1:
        after = with_shipment(snap, risk, fc, inbound, best.route.transit_ticks + 1, best.quantity)
        alts.append({"kind": "defer", "quantity": best.quantity, "risk_after": after.p_stockout,
                     "hours_after": after.hours_to_stockout,
                     "note": "same shipment one tick later (e.g. to leave this tick's dispatch to others)"})
    if len(alts) < 2:
        alts.append({"kind": "wait", "quantity": 0.0, "risk_after": risk.p_stockout,
                     "hours_after": risk.hours_to_stockout, "note": "do nothing this tick (risk stays as it is)"})
    return alts


def build(snap: Snapshot, risk: Risk, fc: Forecast, best: Option, others: list[Option],
          inbound: dict[int, float], budget: Budget) -> RecommendationIn:
    """`budget` is already reduced by this shipment, so constraints show what is left for others."""
    route, depot, qty = best.route, best.depot, best.quantity
    after = with_shipment(snap, risk, fc, inbound, route.transit_ticks, qty)
    st = snap.station(risk.station_id)
    hours = risk.hours_to_stockout
    horizon_h = len(fc.mean) * snap.instance.tick_minutes / 60
    transit_h = (route.transit_ticks + 1) * snap.instance.tick_minutes / 60
    reason = (f"{risk.fuel.title()} stockout in {hours:.1f}h" if hours is not None
              else f"{risk.fuel.title()} stockout risk {risk.p_stockout:.0%} within {horizon_h:.0f}h")

    constraints = [
        f"limited by: {best.binding}",
        f"route max shipment {route.max_shipment:,.0f} L",
        f"transit {route.transit_ticks} ticks (~{transit_h:.1f}h)",
        f"depot {risk.fuel} stock left after this {max(budget.stock[depot.id].get(risk.fuel, 0.0), 0.0):,.0f} L "
        f"(keeps a 5% reserve)",
        f"depot dispatch left this tick {max(budget.dispatch[depot.id], 0.0):,.0f} L",
        f"station headroom incl. in-transit {max(best.limits['station headroom'], 0.0):,.0f} L",
    ]
    if best.constrained:
        constraints.append("depot constrained: dispatch capped at 50%")
    if best.cross_region:
        constraints.append("cross-region backup route (home-region routes unavailable or empty)")

    return RecommendationIn(
        station_id=risk.station_id, depot_id=depot.id, route_id=route.id, fuel=risk.fuel, quantity=qty,
        reason=reason,
        signals=[
            {"name": "Current inventory", "value": round(risk.inventory), "unit": "L"},
            {"name": "Capacity used", "value": round(100 * risk.inventory / risk.capacity) if risk.capacity else 0,
             "unit": "%"},
            {"name": f"Expected demand next {horizon_h:.0f}h", "value": round(risk.expected_demand), "unit": "L"},
            {"name": "Already in transit", "value": round(risk.inbound), "unit": "L"},
            {"name": "Stockout probability", "value": round(risk.p_stockout, 2)},
            {"name": "Demand multiplier", "value": st.demand_multiplier if st else 1.0},
            {"name": "Forecast source", "value": fc.source},
            {"name": "Forecast calibration", "value": round(fc.calibration, 2)},
        ],
        constraints=constraints,
        impact={"risk_before": risk.p_stockout, "risk_after": after.p_stockout,
                "hours_before": risk.hours_to_stockout, "hours_after": after.hours_to_stockout},
        confidence=confidence(snap, fc, best.constrained),
        alternatives=_alternatives(snap, risk, fc, best, others, inbound),
        binding=best.binding, transit_ticks=route.transit_ticks,
    )
