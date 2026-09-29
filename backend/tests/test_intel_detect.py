"""RS-05 detection checks (docs/results/detection.md). `uv run pytest tests/test_intel_detect.py -s` prints timings."""

from pathlib import Path
from typing import Any

import pytest

from app.intel import evaluate as ev
from app.intel.detect import AlertIn, demand_residuals, detect
from app.intel.forecast import forecast
from app.intel.risk import assess_risk
from app.sim.models import SimEvent, Snapshot
from app.state.store import Store

FIXTURES = Path(__file__).parent / "fixtures"
SPIKE_START, SPIKE_END = 100, 124  # spike.json: demand_spike ×1.8 on region-dhaka


@pytest.fixture(scope="module")
def spike() -> dict[str, Any]:
    return ev.load(FIXTURES / "spike.json")


@pytest.fixture(scope="module")
def baseline() -> dict[str, Any]:
    return ev.load(FIXTURES / "baseline.json")


def run(snap: Snapshot, seen: dict[str, float] | None = None) -> list[AlertIn]:
    fcs = forecast(snap)
    return detect(snap, assess_risk(snap, fcs), fcs, {} if seen is None else seen)


def keys(alerts: list[AlertIn], type_: str) -> set[str]:
    return {a.key for a in alerts if a.type == type_}


def test_spike_raised_within_two_ticks_and_resolved_after(spike: dict[str, Any]) -> None:
    """Replay every tick through the real Store: open when detected, resolve when the key disappears."""
    store, seen = Store(), {}
    opened: dict[str, int] = {}
    for t in range(SPIKE_START - 6, SPIKE_END + 10):
        for a in store.sync_alerts(t, run(ev.snapshot_at(spike, t), seen)):
            if a.type == "demand_spike" and a.severity == "warning":
                opened.setdefault(a.station_id or "", t)
    dhaka = {s.id for s in ev.snapshot_at(spike, SPIKE_START).stations if s.region_id == "region-dhaka"}
    print(f"\nRS-05 spike ×1.8 starts at row {SPIKE_START}: demand_spike opened at {opened}")
    assert set(opened) == dhaka, "only the spiked region may alert"
    assert all(t <= SPIKE_START + 2 for t in opened.values())
    still_active = [a for a in store.alerts.values() if a.type == "demand_spike" and a.resolved_at is None]
    assert not still_active, "alerts must resolve once the spike is over"


def test_announced_spike_warns_before_it_starts(spike: dict[str, Any]) -> None:
    alerts = run(ev.snapshot_at(spike, SPIKE_START - 4))
    info = [a for a in alerts if a.key.startswith("spike_scheduled:")]
    assert len(info) == 1 and info[0].severity == "info" and f"tick {SPIKE_START}" in info[0].message
    started = run(ev.snapshot_at(spike, SPIKE_START + 1))
    assert not any(a.key.startswith("spike_scheduled:") for a in started)  # gone once it starts


@pytest.mark.parametrize("name", ["baseline", "spike"])
def test_no_false_spikes_from_noise(name: str, request: pytest.FixtureRequest) -> None:
    fx = request.getfixturevalue(name)
    worst = 0.0
    for t in range(8, 193):
        snap = ev.snapshot_at(fx, t)
        for st in snap.stations:
            spiked_region = name == "spike" and st.region_id == "region-dhaka" and SPIKE_START <= t <= SPIKE_END + 5
            if not spiked_region:
                worst = max([worst, *(r.z for r in demand_residuals(snap, st))])
    print(f"\n{name}: largest noise-only z = {worst:.2f} (alert threshold 5)")
    assert worst < 5


def test_busier_world_is_not_a_spike(baseline: dict[str, Any]) -> None:
    """Judges' sim with 30% more demand everywhere: the station's own recent level is 'normal'."""
    snap = ev.snapshot_at(baseline, 120)
    for row in snap.demand_history:
        row.demand_liters *= 1.3
    assert "demand_spike" not in {a.type for a in run(snap)}


def test_unannounced_jump_is_detected(baseline: dict[str, Any]) -> None:
    snap = ev.snapshot_at(baseline, 120)
    st = snap.stations[0]
    for row in snap.demand_history:
        if row.station_id == st.id and row.tick >= 118:
            row.demand_liters *= 1.6
    spikes = [a for a in run(snap) if a.type == "demand_spike"]
    assert [a.station_id for a in spikes] == [st.id] and "no announced event" in spikes[0].message


def test_status_alerts_name_the_end_tick(snap: Snapshot) -> None:
    t = snap.tick
    st, rt, dp = snap.stations[0], snap.routes[0], snap.depots[0]
    st.status, rt.status, dp.status = "OUTAGE", "DISRUPTED", "CONSTRAINED"
    snap.events += [
        SimEvent(
            id=71,
            type="station_outage",
            start_tick=t - 2,
            end_tick=t + 5,
            status="ACTIVE",
            parameters={"station_ids": [st.id]},
        ),
        SimEvent(
            id=72,
            type="route_disruption",
            start_tick=t - 2,
            end_tick=t + 9,
            status="ACTIVE",
            parameters={"route_ids": [rt.id]},
        ),
        SimEvent(id=73, type="depot_constraint", start_tick=t - 2, end_tick=t + 3, status="ACTIVE", parameters={}),
    ]
    by_type = {a.type: a for a in run(snap)}
    assert f"until tick {t + 5}" in by_type["station_outage"].message
    assert f"until tick {t + 9}" in by_type["route_disrupted"].message
    assert f"until tick {t + 3}" in by_type["depot_constrained"].message
    assert "50%" in by_type["depot_constrained"].message
    assert by_type["station_outage"].severity == "critical"


def test_stockout_and_stale_alerts(snap: Snapshot) -> None:
    snap.stations[0].inventory["DIESEL"] = 0.0
    snap.stale = True
    alerts = run(snap)
    assert f"stockout:{snap.stations[0].id}:DIESEL" in keys(alerts, "stockout_risk")
    assert keys(alerts, "data_stale") == {"stale"}


def test_supply_delay_by_status_or_moved_tick_and_shortfall(snap: Snapshot) -> None:
    open_arrivals = [a for a in snap.supply_arrivals if a.status != "ARRIVED"]
    a, b = open_arrivals[0], open_arrivals[1]
    seen: dict[str, float] = {}
    assert not keys(run(snap, seen), "supply_delay")  # first sight: remembered, nothing to report
    a.status = "DELAYED"  # the sim's own flag
    b.planned_tick += 8  # moved without the flag: we still notice
    b.quantity *= 0.5
    alerts = run(snap, seen)
    assert keys(alerts, "supply_delay") == {f"delay:{a.id}", f"delay:{b.id}"}
    assert "by 8 ticks (2.0 h)" in next(x.message for x in alerts if x.key == f"delay:{b.id}")
    assert keys(alerts, "supply_shortfall") == {f"shortfall:{b.id}"}


def test_keys_are_stable_and_cleared_conditions_resolve(snap: Snapshot) -> None:
    store = Store()
    snap.routes[0].status = "DISRUPTED"
    created = store.sync_alerts(snap.tick, run(snap))
    again = store.sync_alerts(snap.tick + 1, run(snap))
    route_alert = next(a for a in created if a.type == "route_disrupted")
    assert again == [] and store.alerts[route_alert.id].resolved_at is None  # same key: no duplicate
    snap.routes[0].status = "AVAILABLE"
    store.sync_alerts(snap.tick + 2, run(snap))
    assert store.alerts[route_alert.id].resolved_at is not None


def test_unknown_profile_and_odd_events_do_not_crash(snap: Snapshot) -> None:
    snap.stations[0].demand_profile = "brand_new"
    snap.events.append(
        SimEvent(
            id=80,
            type="demand_spike",
            start_tick=snap.tick + 3,
            end_tick=None,
            status="SCHEDULED",
            parameters={"multiplier": "x", "region_ids": "oops"},
        )
    )
    assert isinstance(run(snap), list)
    assert demand_residuals(snap, snap.stations[0]) == []
