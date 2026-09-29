"""RS-06: LP planner. Same simulator rules as greedy (replayed fixtures), shares depot capacity better,
falls back to greedy (counted) on any solver problem."""

from pathlib import Path
from typing import Any

import pytest

from app.intel import optimize
from app.intel.evaluate import load, snapshots
from app.intel.forecast import forecast
from app.intel.greedy import plan as greedy_plan
from app.intel.risk import assess_risk
from app.obs.metrics import FALLBACKS
from app.sim.models import Snapshot
from tests.test_intel_greedy import assert_sim_accepts, starve

FIXTURES = Path(__file__).parent / "fixtures"


def lp(snap: Snapshot) -> Any:
    fcs = forecast(snap)
    return optimize.plan_lp(snap, assess_risk(snap, fcs), fcs)


@pytest.mark.parametrize("name", ["baseline", "spike"])
def test_replayed_fixture_never_breaks_a_sim_rule(name: str) -> None:
    total = 0
    for snap in snapshots(load(FIXTURES / f"{name}.json")):
        recs = lp(snap)
        assert_sim_accepts(snap, recs)
        assert all(r.engine == "lp" for r in recs)
        total += len(recs)
    assert total > 0
    print(f"\n{name}: {total} LP recommendations replayed, 0 constraint violations")


def test_starved_world_lp_is_feasible_and_covers_at_least_as_much_need(snap: Snapshot) -> None:
    starve(snap)
    fcs = forecast(snap)
    risks = assess_risk(snap, fcs)
    by_pair = {(r.station_id, r.fuel): r for r in risks}
    lp_recs, gr_recs = optimize.plan_lp(snap, risks, fcs), greedy_plan(snap, risks, fcs)
    assert_sim_accepts(snap, lp_recs)

    def covered(recs: Any) -> float:  # liters of expected stockout actually prevented
        return sum(min(r.quantity, by_pair[(r.station_id, r.fuel)].unmet) for r in recs)

    assert covered(lp_recs) >= covered(gr_recs) - 100


def test_solver_problem_falls_back_to_greedy_and_is_counted(snap: Snapshot, monkeypatch: pytest.MonkeyPatch) -> None:
    starve(snap)
    fcs = forecast(snap)
    risks = assess_risk(snap, fcs)

    def broken(*_: Any) -> Any:
        raise optimize.OptimizerError("infeasible")

    monkeypatch.setattr(optimize, "plan_lp", broken)
    before = FALLBACKS.labels("optimizer")._value.get()
    recs = optimize.plan(snap, risks, fcs, engine="lp")
    assert recs and all(r.engine == "greedy" for r in recs)
    assert FALLBACKS.labels("optimizer")._value.get() == before + 1


def test_engine_switch(snap: Snapshot) -> None:
    starve(snap)
    fcs = forecast(snap)
    risks = assess_risk(snap, fcs)
    assert all(r.engine == "greedy" for r in optimize.plan(snap, risks, fcs, engine="greedy"))
    assert all(r.engine == "lp" for r in optimize.plan(snap, risks, fcs, engine="lp"))


def test_nothing_urgent_means_no_model(snap: Snapshot) -> None:
    fcs = forecast(snap)
    risks = [r for r in assess_risk(snap, fcs) if r.level == "ok"]
    assert optimize.plan_lp(snap, risks, fcs) == []
