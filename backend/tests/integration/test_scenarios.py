"""End-to-end scenarios against a real simulator (RG-07). `uv run pytest -m sim` (see conftest.py)."""

import asyncio

import pytest

from app.config import settings
from app.decisions.service import DecisionError
from app.intel.forecast import forecast

from .world import World

pytestmark = pytest.mark.sim

# Baseline scenario with no allocations: the first station runs dry at tick 65 and critical alerts start
# around tick 36 (docs/results/risk.md). These ticks give the planner real work without hard-coding ids.
FIRST_CRITICAL_TICK = 40
MANY_CRITICAL_TICK = 56


async def test_normal_refill_reaches_the_station(world: World) -> None:
    await world.step(FIRST_CRITICAL_TICK)
    assert "stockout_risk" in world.active_alert_types()
    recs = sorted(world.pending(), key=lambda r: r.impact.get("hours_before") or 1e9)
    assert recs, "a critical station must get a recommendation"
    rec = recs[0]

    decision = await world.decisions.approve(rec.id, actor="it", updated_tick=rec.updated_tick)
    assert decision.error_code is None and decision.allocation_id is not None
    with pytest.raises(DecisionError) as again:  # double click: no second allocation
        await world.decisions.approve(rec.id, actor="it", updated_tick=rec.updated_tick)
    assert again.value.code == "NOT_PENDING"
    snap = await world.run()
    assert sum(a.idempotency_key == decision.idempotency_key for a in snap.allocations) == 1

    alloc = next(a for a in snap.allocations if a.id == decision.allocation_id)
    route = snap.route(alloc.route_id)
    assert route is not None
    snap = await world.step(route.transit_ticks + 3)
    alloc = next(a for a in snap.allocations if a.id == decision.allocation_id)
    assert alloc.status == "ARRIVED"
    assert decision.allocation_status == "ARRIVED"  # lifecycle tracked on our side too


async def test_demand_spike_is_forecast_then_detected(world: World) -> None:
    snap = world.snap
    region = snap.stations[0].region_id
    start = snap.tick + 4
    await world.event("demand_spike", start, 24, region_ids=[region], multiplier=1.8)
    snap = await world.step()

    # scheduled but not started: the forecast already carries ×1.8 for the spiked rows, only in that region
    without = forecast(snap.model_copy(update={"events": []}), settings.forecast_horizon_ticks)
    k = start + 1 - snap.tick
    for st in snap.stations:
        fuel = next(iter(st.capacity))
        ratio = world.store.forecasts[(st.id, fuel)].mean[k] / without[(st.id, fuel)].mean[k]
        assert ratio == pytest.approx(1.8 if st.region_id == region else 1.0, rel=0.05), st.id

    snap = await world.step(start + 2 - snap.tick)
    spiking = {a.station_id for a in world.store.alerts.values() if a.type == "demand_spike" and a.resolved_at is None}
    in_region = {s.id for s in snap.stations if s.region_id == region}
    assert spiking and spiking <= in_region


async def test_route_disruption_reroutes(world: World) -> None:
    snap = await world.step(MANY_CRITICAL_TICK)
    available = {r.id for r in snap.routes if r.status == "AVAILABLE"}
    two_routes = {
        s.id
        for s in snap.stations
        if sum(r.destination_station_id == s.id and r.id in available for r in snap.routes) >= 2
    }
    rec = next((r for r in world.pending() if r.station_id in two_routes), None)
    assert rec is not None, "need a pending rec for a station with a backup route"

    await world.event("route_disruption", snap.tick, 30, route_ids=[rec.route_id])
    snap = await world.step()
    assert snap.route(rec.route_id).status == "DISRUPTED"  # type: ignore[union-attr]
    assert "route_disrupted" in world.active_alert_types()
    assert all(r.route_id != rec.route_id for r in world.pending())
    new = next((r for r in world.pending() if (r.station_id, r.fuel) == (rec.station_id, rec.fuel)), None)
    assert new is not None and new.route_id != rec.route_id, "planner must switch to the backup route"

    decision = await world.decisions.approve(new.id, actor="it", updated_tick=new.updated_tick)
    assert decision.error_code is None and decision.allocation_id is not None
    route = snap.route(new.route_id)
    assert route is not None
    snap = await world.step(route.transit_ticks + 3)
    assert next(a for a in snap.allocations if a.id == decision.allocation_id).status == "ARRIVED"


async def test_error_rate_fault_degrades_then_recovers(world: World) -> None:
    world.client.backoff_s = 0.01  # keep retries fast; the breaker logic is unchanged
    world.client.breaker.reset_after_s = 1.0  # half-open after 1 s instead of 15 s (the one wall-clock wait)
    world.engine.mode = "auto"
    good = await world.step(4)

    await world.fault("error_rate", 120, rate=1.0)  # every /v1 call fails (except /v1/health)
    await world.run()
    assert world.store.degraded, "sim failures must switch to degraded mode"
    assert world.store.snapshot is good, "degraded mode keeps serving the last known good state"
    assert "sim_degraded" in world.active_alert_types()
    assert world.client.breaker.state != "closed"
    assert world.engine.auto_blocked, "auto mode must pause while the sim is failing"

    await world.clear_faults()
    await asyncio.sleep(world.client.breaker.reset_after_s + 0.2)
    await world.run()
    assert not world.store.degraded and world.client.breaker.state == "closed"
    assert "sim_degraded" not in world.active_alert_types()
    assert world.engine.auto_blocked is None


async def test_auto_mode_submits_confident_recs_and_pauses_on_stale_data(world: World) -> None:
    world.engine.mode = "auto"
    await world.step(FIRST_CRITICAL_TICK)
    auto = [d for d in world.store.decisions if d.mode == "auto" and d.action == "approve"]
    assert auto, "auto mode must act on confident recommendations"
    recs = world.store.recommendations
    assert all(
        recs[d.recommendation_id].confidence >= settings.auto_confidence_min
        for d in auto
        if d.recommendation_id is not None
    )
    assert all(r.confidence < settings.auto_confidence_min for r in world.pending())
    keys = {d.idempotency_key for d in auto if d.allocation_id is not None}
    assert keys and keys <= {a.idempotency_key for a in (await world.run()).allocations}

    await world.fault("stale_data", 120)
    before = len(world.store.decisions)
    snap = await world.step(4)
    assert snap.stale and world.engine.auto_blocked
    assert len(world.store.decisions) == before, "no auto submissions on stale data"
    await world.clear_faults()
    await world.step()
    assert world.engine.auto_blocked is None
