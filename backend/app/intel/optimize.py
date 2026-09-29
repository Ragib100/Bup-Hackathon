"""LP planner (RS-06): one OR-Tools GLOP model for the whole tick, with greedy as the fallback.

Greedy serves the most urgent (station, fuel) first and lets it take all the depot capacity it wants. The LP
shares depot stock and dispatch across every station at once:

  vars    x[o] ≥ 0          liters on option o = (route, fuel) for an urgent (station, fuel) pair p
          short[p], gap[p]  liters of p's stockout need / refill target left uncovered
  min     Σ_p w_p·(STOCKOUT·short[p] + gap[p]) + Σ_o cost_o·x[o]       (liters in 1,000 L)
  s.t.    x[o] ≤ min(route max shipment, refill to 85% at that route's arrival)       per option
          Σ_{o∈p} x[o] ≤ station headroom incl. in-transit                             per pair
          Σ_{o from d} x[o] ≤ dispatch left (OPEN 100% / CONSTRAINED 50%)             per depot
          Σ_{o from d, fuel f} x[o] ≤ stock − reserve                                  per depot, fuel
          short[p] ≥ need_p − Σ_{o∈p} x[o],  gap[p] ≥ refill_p − Σ_{o∈p} x[o]
  w_p = 1 + 2·p_stockout; cost prefers fast, home-region, OPEN routes (same order as greedy).
The CONTRACTS allow one recommendation per pair, so each pair ships on its largest route (x floored to 100 L,
≥ 500 L). Flooring only lowers quantities, so every constraint still holds. Same limits as greedy.size(), so
the simulator accepts every LP shipment too (tests replay fixtures). 2 s time limit; any problem → greedy +
fallback_activations_total{component="optimizer"}.
"""

import math
import time
from typing import Literal

from ortools.linear_solver import pywraplp  # type: ignore[import-untyped]

from app.intel import greedy
from app.intel.forecast import Forecast
from app.intel.greedy import MIN_QTY, REFILL, Budget, Option, RecommendationIn, options_for, urgent
from app.intel.recommend import build
from app.intel.risk import Risk, inbound_by_tick
from app.obs.logging import log
from app.obs.metrics import record_fallback
from app.sim.models import Snapshot

TIME_LIMIT_MS = 2000
STOCKOUT = 10.0  # a liter that prevents a stockout is worth 10 liters of topping up


class OptimizerError(Exception):
    pass


def _cost(o: Option) -> float:
    """Per 1,000 L. Tiny next to shortfall weights: only breaks ties the way greedy ranks routes."""
    return 0.01 * o.route.transit_ticks + (0.05 if o.cross_region else 0.0) + (0.05 if o.constrained else 0.0)


def plan_lp(snap: Snapshot, risks: list[Risk], fcs: dict[tuple[str, str], Forecast]) -> list[RecommendationIn]:
    budget = Budget.of(snap)
    pairs: list[tuple[Risk, Forecast, list[Option]]] = []
    for r in urgent(snap, risks):
        fc = fcs.get((r.station_id, r.fuel))
        if fc is None or any(p[0].station_id == r.station_id and p[0].fuel == r.fuel for p in pairs):
            continue
        opts = options_for(snap, r, budget)  # each already sized to every single-shipment limit
        if opts:
            pairs.append((r, fc, opts))
    if not pairs:
        return []

    solver = pywraplp.Solver.CreateSolver("GLOP")
    if solver is None:
        raise OptimizerError("GLOP solver not available")
    solver.SetTimeLimit(TIME_LIMIT_MS)
    k = 1000.0  # work in 1,000 L so coefficients stay well scaled
    x: dict[tuple[int, int], pywraplp.Variable] = {}
    by_depot: dict[str, list[pywraplp.Variable]] = {}
    by_depot_fuel: dict[tuple[str, str], list[pywraplp.Variable]] = {}
    objective = solver.Objective()
    for i, (r, _, opts) in enumerate(pairs):
        for j, o in enumerate(opts):
            v = solver.NumVar(0.0, o.quantity / k, f"x_{i}_{j}")
            x[(i, j)] = v
            by_depot.setdefault(o.depot.id, []).append(v)
            by_depot_fuel.setdefault((o.depot.id, r.fuel), []).append(v)
            objective.SetCoefficient(v, _cost(o))
        sent = [x[(i, j)] for j in range(len(opts))]
        headroom = max(opts[0].limits["station headroom"], 0.0) / k
        solver.Add(solver.Sum(sent) <= headroom)
        refill = max(max(o.limits[REFILL] for o in opts), 0.0) / k
        need = min(max(r.unmet, 0.0) / k, refill)
        weight = 1.0 + 2.0 * r.p_stockout
        short = solver.NumVar(0.0, solver.infinity(), f"short_{i}")
        gap = solver.NumVar(0.0, solver.infinity(), f"gap_{i}")
        solver.Add(short >= need - solver.Sum(sent))
        solver.Add(gap >= refill - solver.Sum(sent))
        objective.SetCoefficient(short, weight * STOCKOUT)
        objective.SetCoefficient(gap, weight)
    for d, vs in by_depot.items():
        solver.Add(solver.Sum(vs) <= max(budget.dispatch[d], 0.0) / k)
    for (d, f), vs in by_depot_fuel.items():
        solver.Add(solver.Sum(vs) <= max(budget.stock[d].get(f, 0.0), 0.0) / k)
    objective.SetMinimization()

    started = time.perf_counter()
    status = solver.Solve()
    if status != pywraplp.Solver.OPTIMAL:
        raise OptimizerError(f"GLOP status {status} after {time.perf_counter() - started:.2f}s")

    inbound = inbound_by_tick(snap)
    chosen: list[tuple[Risk, Forecast, Option, list[Option]]] = []
    for i, (r, fc, opts) in enumerate(pairs):
        j = max(range(len(opts)), key=lambda j: x[(i, j)].solution_value())
        qty = math.floor(x[(i, j)].solution_value() * k / 100 + 1e-6) * 100
        if qty < MIN_QTY:
            continue
        o = opts[j]
        binding = o.binding if qty >= o.quantity else "LP: depot capacity shared with more urgent stations"
        chosen.append((r, fc, Option(o.route, o.depot, float(qty), binding, o.limits, o.cross_region),
                       [a for a in opts if a is not o]))
    recs: list[RecommendationIn] = []
    for r, _, best, _ in chosen:  # budget reduced first, so constraints show what is left for others
        budget.take(best.depot.id, r.fuel, best.quantity)
    for r, fc, best, others in chosen:
        rec = build(snap, r, fc, best, others, inbound.get((r.station_id, r.fuel), {}), budget)
        rec.engine = "lp"
        rec.constraints.insert(0, "planned by LP optimizer (shares depot capacity across all stations)")
        recs.append(rec)
    return recs


def plan(snap: Snapshot, risks: list[Risk], fcs: dict[tuple[str, str], Forecast],
         engine: Literal["lp", "greedy", "rl"] | None = None) -> list[RecommendationIn]:
    """The planner the pipeline uses: PLANNER setting (default greedy, the benchmark winner, see
    docs/results/optimizer.md). "lp" uses the LP with greedy as the fallback. Never raises for an LP problem."""
    from app.config import settings

    chosen = engine or settings.planner
    if chosen == "greedy":
        return greedy.plan(snap, risks, fcs)
    if chosen == "rl":  # learned fill target (intel/rl.py), greedy does the legal sizing
        from app.intel import rl

        return greedy.plan(snap, risks, fcs, fill_target=rl.fill_target(snap, risks))
    try:
        return plan_lp(snap, risks, fcs)
    except Exception as e:  # noqa: BLE001 - any optimizer problem → greedy, counted
        log.warning("fallback", component="optimizer", error=f"{type(e).__name__}: {e}"[:200])
        record_fallback("optimizer")
        return greedy.plan(snap, risks, fcs)
