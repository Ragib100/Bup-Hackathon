"""RS-04: greedy allocator + recommendation builder. The whole plan of every recorded tick must be accepted by
the simulator (every 409 rule in docs/SIMULATOR.md, checked jointly, not per shipment), plus the depot policy."""

from pathlib import Path

import pytest

from app.intel.evaluate import load, snapshots
from app.intel.forecast import forecast
from app.intel.greedy import DEPOT_RESERVE, DISPATCH_SHARE, RecommendationIn, plan
from app.intel.risk import assess_risk, inbound_by_tick
from app.sim.models import ACTIVE_ALLOCATION, Snapshot

FIXTURES = Path(__file__).parent / "fixtures"


def plan_for(snap: Snapshot) -> list[RecommendationIn]:
    fcs = forecast(snap)
    return plan(snap, assess_risk(snap, fcs), fcs)


def starve(snap: Snapshot, station_id: str | None = None) -> None:
    for st in snap.stations:
        if station_id in (None, st.id):
            for f in st.inventory:
                st.inventory[f] = st.capacity[f] * 0.05


def assert_sim_accepts(snap: Snapshot, recs: list[RecommendationIn]) -> None:
    """Every rule the sim checks on POST /v1/allocations, for all recommendations sent in the same tick."""
    pairs = [(r.station_id, r.fuel) for r in recs]
    assert len(pairs) == len(set(pairs)), "one recommendation per (station, fuel)"
    pending = {d.id: sum(a.quantity for a in snap.allocations
                         if a.status == "PENDING" and a.source_depot_id == d.id) for d in snap.depots}
    inbound = inbound_by_tick(snap)
    sent: dict[str, float] = {}
    sent_fuel: dict[tuple[str, str], float] = {}
    for r in recs:
        route, st, dp = snap.route(r.route_id), snap.station(r.station_id), snap.depot(r.depot_id)
        assert route and st and dp
        assert route.source_depot_id == dp.id and route.destination_station_id == st.id  # ROUTE_MISMATCH
        assert dp.status in DISPATCH_SHARE  # DEPOT_CLOSED
        assert st.status == "OPEN"  # STATION_CLOSED
        assert route.status == "AVAILABLE"  # ROUTE_DISRUPTED
        assert 500 <= r.quantity <= route.max_shipment and r.quantity % 100 == 0  # ROUTE_CAPACITY_EXCEEDED
        on_way = sum(inbound.get((st.id, r.fuel), {}).values())
        assert st.inventory[r.fuel] + on_way + r.quantity <= st.capacity[r.fuel]  # DESTINATION_CAPACITY (+ overflow)
        sent[dp.id] = sent.get(dp.id, 0) + r.quantity
        sent_fuel[(dp.id, r.fuel)] = sent_fuel.get((dp.id, r.fuel), 0) + r.quantity
        imp = r.impact
        assert imp["risk_before"] is not None and imp["risk_after"] is not None
        assert imp["risk_after"] <= imp["risk_before"] + 1e-9
        assert r.reason and r.signals and r.constraints and 0.2 <= r.confidence <= 0.95
        assert len(r.alternatives) == 2
    for d in snap.depots:
        cap = DISPATCH_SHARE.get(d.status, 0.0) * d.dispatch_capacity_per_tick
        assert pending[d.id] + sent.get(d.id, 0) <= max(cap, pending[d.id])  # DISPATCH_CAPACITY_EXCEEDED
        for f, inv in d.inventory.items():  # INSUFFICIENT_INVENTORY, keeping our reserve
            assert sent_fuel.get((d.id, f), 0) <= inv - DEPOT_RESERVE * d.capacity[f] + 1e-6


@pytest.mark.parametrize("name", ["baseline", "spike"])
def test_replayed_fixture_never_breaks_a_sim_rule(name: str) -> None:
    total = 0
    for snap in snapshots(load(FIXTURES / f"{name}.json")):
        recs = plan_for(snap)
        assert_sim_accepts(snap, recs)
        total += len(recs)
    assert total > 0, "the fixture has real stockouts, so the planner must propose something"
    print(f"\n{name}: {total} recommendations replayed, 0 constraint violations")


def test_starved_world_plan_is_feasible_as_a_whole(snap: Snapshot) -> None:
    starve(snap)
    recs = plan_for(snap)
    assert len(recs) >= 4
    assert_sim_accepts(snap, recs)


def test_constrained_depot_is_capped_ranked_last_and_explained(snap: Snapshot) -> None:
    starve(snap)
    dp = next(d for d in snap.depots if d.region_id == snap.stations[0].region_id)
    dp.status = "CONSTRAINED"
    recs = plan_for(snap)
    assert_sim_accepts(snap, recs)
    from_dp = [r for r in recs if r.depot_id == dp.id]
    assert sum(r.quantity for r in from_dp) <= 0.5 * dp.dispatch_capacity_per_tick
    assert all("depot constrained: dispatch capped at 50%" in r.constraints for r in from_dp)


def test_unknown_depot_status_is_not_shippable(snap: Snapshot) -> None:
    starve(snap)
    dp = snap.depots[0]
    dp.status = "CLOSED"
    recs = plan_for(snap)
    assert recs and all(r.depot_id != dp.id for r in recs)
    assert all(a.get("depot_id") != dp.id for r in recs for a in r.alternatives)


def test_home_region_beats_a_faster_cross_region_route(snap: Snapshot) -> None:
    st = snap.stations[0]
    starve(snap, st.id)
    home = [r for r in snap.routes if r.destination_station_id == st.id
            and (d := snap.depot(r.source_depot_id)) is not None and d.region_id == st.region_id]
    assert home
    for r in home:
        r.transit_ticks = 6  # slower than any backup route
    recs = [r for r in plan_for(snap) if r.station_id == st.id]
    home_ids = {h.id for h in home}
    assert recs[0].route_id in home_ids  # most urgent fuel: home route although it is slower
    backups = [r for r in recs if r.route_id not in home_ids]
    if backups:  # only once the home depot's dispatch for this tick is used up
        home_dp = snap.depot(recs[0].depot_id)
        assert home_dp is not None
        used = sum(r.quantity for r in recs if r.route_id in home_ids)
        assert used + backups[0].quantity > home_dp.dispatch_capacity_per_tick
        assert any("cross-region backup" in c for c in backups[0].constraints)


def test_in_transit_fuel_shrinks_the_shipment(snap: Snapshot) -> None:
    st = snap.stations[0]
    starve(snap, st.id)
    before = {r.fuel: r.quantity for r in plan_for(snap) if r.station_id == st.id}
    fuel = next(iter(before))
    route = next(r for r in snap.routes if r.destination_station_id == st.id)
    from app.sim.models import Allocation

    big = st.capacity[fuel] - st.inventory[fuel] - 1000  # leaves 1,000 L of room
    snap.allocations.append(Allocation(
        id=999, idempotency_key="x", source_depot_id=route.source_depot_id, destination_station_id=st.id,
        route_id=route.id, fuel_type=fuel, quantity=big, created_tick=snap.tick, status="IN_TRANSIT",
        expected_arrival_tick=snap.tick + 1))
    assert "IN_TRANSIT" in ACTIVE_ALLOCATION
    after = {r.fuel: r.quantity for r in plan_for(snap) if r.station_id == st.id}
    assert after.get(fuel, 0) <= 1000 < before[fuel]


def test_alternatives_have_route_fallbacks_or_explain_waiting(snap: Snapshot) -> None:
    starve(snap)
    for r in plan_for(snap):
        kinds = [a["kind"] for a in r.alternatives]
        assert set(kinds) <= {"route", "partial", "defer", "wait"}
        for a in r.alternatives:
            if a["kind"] in ("route", "partial"):  # the decision service can submit these as they are
                assert {"depot_id", "route_id", "quantity"} <= a.keys() and a["quantity"] >= 500
            assert a["risk_after"] is not None
