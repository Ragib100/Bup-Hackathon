"""Pipeline behaviour when the simulator misbehaves (fake client, no network)."""

import json
from pathlib import Path
from typing import Any

from app.decisions.service import DecisionService
from app.pipeline import Engine
from app.sim.client import SimInvalidResponse, SimUnavailable
from app.sim.models import Snapshot
from app.state.store import Store

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "snapshot_t8.json").read_text())


class FakeClient:
    def __init__(self) -> None:
        self.next: Any = Snapshot.model_validate(FIXTURE)
        self.stale = False

        class _B:
            state = "closed"

        self.breaker = _B()

    async def snapshot(self) -> Snapshot:
        if isinstance(self.next, Exception):
            raise self.next
        return self.next  # type: ignore[no-any-return]


def make() -> tuple[Engine, Store, FakeClient]:
    store, client = Store(), FakeClient()
    engine = Engine(store, client, DecisionService(store, client))  # type: ignore[arg-type]
    return engine, store, client


def active_types(store: Store) -> set[str]:
    return {a.type for a in store.alerts.values() if a.resolved_at is None}


async def test_invalid_response_keeps_last_snapshot_and_alerts() -> None:
    engine, store, client = make()
    await engine.run_once()
    good = store.snapshot
    client.next = SimInvalidResponse("/v1/depots: 1 validation errors")
    await engine.run_once()
    assert store.snapshot is good and not store.degraded
    assert "sim_invalid_response" in active_types(store)


async def test_outage_degrades_then_recovers() -> None:
    engine, store, client = make()
    await engine.run_once()
    good = client.next
    client.next = SimUnavailable("circuit open")
    await engine.run_once()
    assert store.degraded and store.snapshot is not None and "sim_degraded" in active_types(store)
    client.next = good
    await engine.run_once()
    assert not store.degraded and "sim_degraded" not in active_types(store)


async def test_outage_keeps_stockout_alerts_open() -> None:
    """Regression: a sim outage must not silently resolve the alerts operators need most."""
    engine, store, client = make()
    snap: Snapshot = client.next
    for st in snap.stations:
        for f in st.inventory:
            st.inventory[f] = 10.0
    await engine.run_once()
    before = {k for k in store.active_alert_keys if k.startswith("stockout:")}
    assert before
    client.next = SimUnavailable("down")
    await engine.run_once()
    assert before <= set(store.active_alert_keys)


async def test_pipeline_survives_intel_crash(monkeypatch: Any) -> None:
    import app.pipeline as p

    def boom(*a: Any, **k: Any) -> None:
        raise RuntimeError("model exploded")

    monkeypatch.setattr(p, "forecast", boom)
    monkeypatch.setattr(p, "plan", boom)
    engine, store, _ = make()
    await engine.run_once()
    assert store.snapshot is not None and store.fallbacks["forecast"] == 1 and store.fallbacks["planner"] == 1


async def test_open_breaker_skips_snapshot_attempts() -> None:
    engine, store, client = make()
    await engine.run_once()
    client.next = SimUnavailable("down")
    await engine.run_once()  # → degraded
    calls = {"n": 0}
    real = client.snapshot

    async def counting() -> Snapshot:
        calls["n"] += 1
        return await real()

    client.snapshot = counting  # type: ignore[method-assign]
    client.breaker.state = "open"  # type: ignore[misc]
    for _ in range(5):
        await engine.run_once()
    assert calls["n"] == 0 and store.degraded


async def test_updated_tick_moves_only_when_the_shipment_changes() -> None:
    """Numbers drift every tick; only a different route/depot or a big quantity change is a new version."""
    from dataclasses import replace

    from app.intel.greedy import RecommendationIn

    engine, store, client = make()
    for st in client.next.stations:
        for f in st.inventory:
            st.inventory[f] = 0.05 * st.capacity[f]
    await engine.run_once()
    rec = next(r for r in store.recommendations.values() if r.status == "pending")
    base = RecommendationIn(rec.station_id, rec.depot_id, rec.route_id, rec.fuel, rec.quantity, "r", [], [], {
        "risk_before": 0.9, "risk_after": 0.1, "hours_before": 3.0, "hours_after": None}, 0.8)
    first = rec.updated_tick
    engine._merge_recommendations(first + 1, [replace(base, quantity=rec.quantity + 100)])
    assert rec.updated_tick == first and rec.quantity == base.quantity + 100  # refreshed, same version
    engine._merge_recommendations(first + 2, [replace(base, route_id="route-other")])
    assert rec.updated_tick == first + 2


async def test_card_survives_a_skipped_tick_but_goes_when_no_longer_needed(monkeypatch: Any) -> None:
    """Regression: a rec used to expire the first tick the planner skipped it, so cards blinked at sim speed."""
    import app.pipeline as p

    engine, store, client = make()
    for st in client.next.stations:
        for f in st.inventory:
            st.inventory[f] = 0.05 * st.capacity[f]
    await engine.run_once()
    rec = next(r for r in store.recommendations.values() if r.status == "pending")
    tick = client.next.tick

    other = next(r for r in store.recommendations.values() if r.status == "pending" and r.id != rec.id)
    store.risks[(other.station_id, other.fuel)].level = "ok"  # need gone (e.g. supply arrived): drop at once

    engine._merge_recommendations(tick + 1, [])  # planner skipped every pair for one tick
    assert rec.status == "pending" and other.status == "expired"

    monkeypatch.setattr(p, "REC_GRACE_S", 0.0)
    engine._merge_recommendations(tick + p.REC_GRACE_TICKS, [])  # skipped for the whole grace period
    assert rec.status == "expired"
