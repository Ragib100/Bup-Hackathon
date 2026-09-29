"""RS-03 risk engine checks (docs/results/risk.md).
`uv run pytest tests/test_intel_risk.py -s` prints the lead times."""

from pathlib import Path
from typing import Any

import pytest

from app.intel import evaluate as ev
from app.intel.forecast import Forecast, forecast
from app.intel.risk import assess_depot_risk, assess_risk, evaluate
from app.sim.models import Allocation, SimEvent, Snapshot

FIXTURES = Path(__file__).parent / "fixtures"


def flat(n: int = 8, per_row: float = 100.0) -> Forecast:
    return Forecast([per_row] * n, [0.0] * n, "profile")


def risk_of(snap: Snapshot, station_id: str, fuel: str) -> Any:
    return {(r.station_id, r.fuel): r for r in assess_risk(snap, forecast(snap))}[(station_id, fuel)]


def test_inventory_never_goes_negative_and_shortfall_is_unmet(snap: Snapshot) -> None:
    st = snap.stations[0]
    st.inventory["DIESEL"] = 250.0
    r = evaluate(snap, st.id, "DIESEL", flat(), {})
    assert min(r.projected) == 0.0 and r.unmet == pytest.approx(8 * 100 - 250)
    assert r.hours_to_stockout == pytest.approx(2.5 * snap.instance.tick_minutes / 60)
    assert r.level == "critical" and r.p_stockout == 1.0


def test_arrival_lands_after_its_own_row(snap: Snapshot) -> None:
    """Arrival tick A lands after row A is consumed (probe A): projected[k] is tick T+k+1."""
    st, t = snap.stations[0], snap.tick
    st.inventory["DIESEL"] = 1000.0
    r = evaluate(snap, st.id, "DIESEL", flat(), {t + 2: 500.0})
    assert r.projected[:4] == [900.0, 800.0, 1200.0, 1100.0]
    assert r.inbound == 500.0


def test_in_transit_shipment_prevents_the_stockout(snap: Snapshot) -> None:
    st = snap.stations[0]
    route = next(rt for rt in snap.routes if rt.destination_station_id == st.id)
    st.inventory["DIESEL"] = 150.0
    before = risk_of(snap, st.id, "DIESEL")
    snap.allocations.append(
        Allocation(
            id=99,
            idempotency_key="t",
            source_depot_id=route.source_depot_id,
            destination_station_id=st.id,
            route_id=route.id,
            fuel_type="DIESEL",
            quantity=6000,
            created_tick=snap.tick - 1,
            departure_tick=snap.tick,
            expected_arrival_tick=snap.tick + 1,
            status="IN_TRANSIT",
        )
    )
    after = risk_of(snap, st.id, "DIESEL")
    assert before.level == "critical" and after.inbound == 6000
    assert after.unmet < before.unmet and after.p_stockout < before.p_stockout


def test_pending_allocation_uses_estimated_arrival(snap: Snapshot) -> None:
    st = snap.stations[0]
    route = next(rt for rt in snap.routes if rt.destination_station_id == st.id)
    snap.allocations.append(
        Allocation(
            id=98,
            idempotency_key="p",
            source_depot_id=route.source_depot_id,
            destination_station_id=st.id,
            route_id=route.id,
            fuel_type="DIESEL",
            quantity=1000,
            created_tick=snap.tick,
            status="PENDING",
        )
    )
    r = risk_of(snap, st.id, "DIESEL")
    arrive_idx = snap.arrival_tick(snap.allocations[-1]) - snap.tick  # lands after row A: projected[A - T]
    assert r.projected[arrive_idx] - r.projected[arrive_idx - 1] > 900  # +1000 minus one row of demand


def test_outage_event_stops_demand_only_inside_its_window(snap: Snapshot) -> None:
    st, t = snap.stations[0], snap.tick
    snap.events.append(
        SimEvent(
            id=50,
            type="station_outage",
            start_tick=t - 2,
            end_tick=t + 3,
            status="ACTIVE",
            parameters={"station_ids": [st.id]},
        )
    )
    st.status = "OUTAGE"
    r = evaluate(snap, st.id, "DIESEL", flat(), {})
    inv = st.inventory["DIESEL"]
    assert r.projected[:4] == [inv] * 4  # rows t..t+3 closed
    assert r.projected[4] == inv - 100  # sales resume after end_tick
    assert r.expected_demand == pytest.approx(4 * 100)


def test_unexplained_outage_blocks_the_whole_horizon(snap: Snapshot) -> None:
    st = snap.stations[0]
    st.status, st.inventory["DIESEL"] = "OUTAGE", 50.0
    r = risk_of(snap, st.id, "DIESEL")
    assert r.hours_to_stockout is None and r.expected_demand == 0 and r.unmet == 0


def test_delayed_supply_lowers_depot_cover(snap: Snapshot) -> None:
    before = {(d.depot_id, d.fuel): d for d in assess_depot_risk(snap)}
    due = [a for a in snap.supply_arrivals if a.status != "ARRIVED" and a.planned_tick <= snap.tick + 96]
    assert due, "fixture must have supply due within a day"
    a = due[0]
    a.status, a.planned_tick = "DELAYED", snap.tick + 200  # pushed out of the 24 h window
    after = {(d.depot_id, d.fuel): d for d in assess_depot_risk(snap)}[(a.depot_id, a.fuel_type)]
    was = before[(a.depot_id, a.fuel_type)]
    assert after.arrivals == pytest.approx(was.arrivals - a.quantity)
    a.planned_tick = snap.tick + 10  # delayed but still inside the window: counted, and reported as delayed
    still = {(d.depot_id, d.fuel): d for d in assess_depot_risk(snap)}[(a.depot_id, a.fuel_type)]
    assert still.delayed == a.quantity and still.arrivals == pytest.approx(was.arrivals)


def test_depot_with_no_stock_and_no_supply_is_critical(snap: Snapshot) -> None:
    for st in snap.stations:
        for f in st.inventory:
            st.inventory[f] = 0.0
    d = snap.depots[0]
    d.inventory["DIESEL"] = 0.0
    snap.supply_arrivals = [a for a in snap.supply_arrivals if not (a.depot_id == d.id and a.fuel_type == "DIESEL")]
    r = {(x.depot_id, x.fuel): x for x in assess_depot_risk(snap)}[(d.id, "DIESEL")]
    assert r.need > 0 and r.cover == 0 and r.level == "critical"


def test_depot_overflow_is_reported(snap: Snapshot) -> None:
    d = snap.depots[0]
    nxt = min(
        (a for a in snap.supply_arrivals if a.depot_id == d.id and a.status != "ARRIVED"), key=lambda a: a.planned_tick
    )
    d.inventory[nxt.fuel_type] = d.capacity[nxt.fuel_type] - 1000
    r = {(x.depot_id, x.fuel): x for x in assess_depot_risk(snap)}[(d.id, nxt.fuel_type)]
    assert r.overflow == pytest.approx(nxt.quantity - 1000)


def test_critical_comes_hours_before_every_real_stockout() -> None:
    """Baseline fixture (no allocations): every station×fuel runs dry within 2 days. Each must be critical
    at least 4 h before its first unmet row, and critical must never fire without a stockout within 8 h."""
    fx = ev.load(FIXTURES / "baseline.json")
    first_unmet: dict[tuple[str, str], int] = {}
    for row in sorted(fx["demand_history"], key=lambda r: r["tick"]):
        if row["unmet_liters"] > 0:
            first_unmet.setdefault((row["station_id"], row["fuel_type"]), row["tick"])
    first_critical: dict[tuple[str, str], int] = {}
    false_alarms = 0
    for s in ev.snapshots(fx):
        for r in assess_risk(s, forecast(s)):
            if r.level == "critical":
                key = (r.station_id, r.fuel)
                first_critical.setdefault(key, s.tick)
                false_alarms += first_unmet.get(key, 10**9) > s.tick + 32

    print("\nRS-03 lead time on baseline.json (critical → first unmet row)")
    assert len(first_unmet) == 12
    for key, unmet_tick in sorted(first_unmet.items(), key=lambda kv: kv[1]):
        crit = first_critical.get(key)
        lead = (unmet_tick - crit) / 4 if crit is not None else None
        print(f"  {key[0]:20} {key[1]:6} critical t{crit} → unmet t{unmet_tick}  lead {lead} h")
        assert lead is not None and lead >= 4, key
    assert false_alarms == 0
