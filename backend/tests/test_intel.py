from app.intel.detect import detect
from app.intel.forecast import forecast, prior_rate
from app.intel.greedy import plan
from app.intel.risk import assess_risk
from app.sim.models import Snapshot


def test_prior_matches_observed_demand(snap: Snapshot) -> None:
    for row in snap.demand_history:
        st = snap.station(row.station_id)
        assert st is not None
        prior = prior_rate(snap, st, row.fuel_type, row.tick)
        assert prior is not None
        assert abs(row.demand_liters - prior) / prior < 0.5  # noise ≤ 12%, generous bound


def test_forecast_covers_every_station_fuel(snap: Snapshot) -> None:
    fcs = forecast(snap, horizon=16)
    assert len(fcs) == sum(len(s.capacity) for s in snap.stations)
    assert all(len(f.mean) == 16 and f.source == "profile" for f in fcs.values())


def test_unknown_profile_falls_back_to_recent_average(snap: Snapshot) -> None:
    snap.stations[0].demand_profile = "something_new"
    fc = forecast(snap, horizon=4)[(snap.stations[0].id, "DIESEL")]
    assert fc.source == "recent" and fc.mean[0] > 0


def test_low_inventory_is_critical(snap: Snapshot) -> None:
    st = snap.stations[0]
    st.inventory["DIESEL"] = 50.0
    risk = {(r.station_id, r.fuel): r for r in assess_risk(snap, forecast(snap))}[(st.id, "DIESEL")]
    assert risk.level == "critical" and risk.hours_to_stockout is not None and risk.hours_to_stockout < 3


def test_outage_station_consumes_nothing(snap: Snapshot) -> None:
    st = snap.stations[0]
    st.status, st.inventory["DIESEL"] = "OUTAGE", 50.0
    risk = {(r.station_id, r.fuel): r for r in assess_risk(snap, forecast(snap))}[(st.id, "DIESEL")]
    assert risk.hours_to_stockout is None


def _starve(snap: Snapshot) -> None:
    for st in snap.stations:
        for f in st.inventory:
            st.inventory[f] = st.capacity[f] * 0.05


def test_plan_respects_every_simulator_rule(snap: Snapshot) -> None:
    _starve(snap)
    fcs = forecast(snap)
    recs = plan(snap, assess_risk(snap, fcs), fcs)
    assert recs, "starved world must produce recommendations"
    used: dict[str, float] = {}
    used_fuel: dict[tuple[str, str], float] = {}
    for r in recs:
        route, st, dp = snap.route(r.route_id), snap.station(r.station_id), snap.depot(r.depot_id)
        assert route and st and dp
        assert route.source_depot_id == dp.id and route.destination_station_id == st.id  # ROUTE_MISMATCH
        assert route.status == "AVAILABLE" and st.status == "OPEN"
        assert 0 < r.quantity <= route.max_shipment  # ROUTE_CAPACITY_EXCEEDED
        assert st.inventory[r.fuel] + r.quantity <= st.capacity[r.fuel]  # DESTINATION_CAPACITY_EXCEEDED
        used[dp.id] = used.get(dp.id, 0) + r.quantity
        used_fuel[(dp.id, r.fuel)] = used_fuel.get((dp.id, r.fuel), 0) + r.quantity
        assert r.impact["risk_after"] is not None and r.impact["risk_before"] is not None
        assert r.impact["risk_after"] <= r.impact["risk_before"]
    for d in snap.depots:
        assert used.get(d.id, 0) <= d.dispatch_capacity_per_tick  # DISPATCH_CAPACITY_EXCEEDED
        for f, inv in d.inventory.items():
            assert used_fuel.get((d.id, f), 0) <= inv  # INSUFFICIENT_INVENTORY


def test_plan_reroutes_around_disruption(snap: Snapshot) -> None:
    mirpur = snap.station("station-mirpur")
    assert mirpur is not None
    for f in mirpur.inventory:
        mirpur.inventory[f] = mirpur.capacity[f] * 0.05
    for rt in snap.routes:
        if rt.id == "route-gazipur-mirpur":
            rt.status = "DISRUPTED"
    fcs = forecast(snap)
    recs = [r for r in plan(snap, assess_risk(snap, fcs), fcs) if r.station_id == "station-mirpur"]
    assert recs and all(r.route_id == "route-patiya-mirpur" for r in recs)


def test_detect_flags_disruptions(snap: Snapshot) -> None:
    snap.routes[0].status = "DISRUPTED"
    snap.stations[1].status = "OUTAGE"
    snap.stations[2].demand_multiplier = 1.8
    fcs = forecast(snap)
    types = {a.type for a in detect(snap, assess_risk(snap, fcs), fcs, {})}
    assert {"route_disrupted", "station_outage", "demand_spike"} <= types
