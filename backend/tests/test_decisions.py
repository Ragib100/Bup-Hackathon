"""Decision flow (RG-06): re-check, REC_CHANGED, frozen retry with the same key, 409 mapping."""

import json
from pathlib import Path
from typing import Any

import pytest

from app.decisions.service import DecisionError, DecisionService
from app.schemas import Recommendation
from app.sim.client import SimDomainError, SimUnavailable
from app.sim.models import Allocation, Route, Snapshot
from app.state.store import Store

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "snapshot_t8.json").read_text())


class FakeSim:
    """Scripted POST /v1/allocations: each call pops the next outcome (Exception or 'ok')."""

    def __init__(self, snap: Snapshot) -> None:
        self.snap = snap
        self.script: list[Any] = []
        self.bodies: list[dict[str, Any]] = []
        self.created: dict[str, Allocation] = {}

        class _B:
            state = "closed"

        self.breaker = _B()

    async def create_allocation(self, body: dict[str, Any]) -> Allocation:
        self.bodies.append(body)
        outcome = self.script.pop(0) if self.script else "ok"
        if isinstance(outcome, Exception):
            raise outcome
        key = body["idempotency_key"]
        if key not in self.created:  # same key + body → the existing allocation (sim idempotency)
            self.created[key] = Allocation(
                id=len(self.created) + 1, idempotency_key=key, source_depot_id=body["source_depot_id"],
                destination_station_id=body["destination_station_id"], route_id=body["route_id"],
                fuel_type=body["fuel_type"], quantity=body["quantity"], created_tick=self.snap.tick, status="PENDING")
        return self.created[key]

    async def routes(self) -> list[Route]:
        return self.snap.routes


def world() -> tuple[DecisionService, Store, FakeSim, Recommendation]:
    snap = Snapshot.model_validate(FIXTURE)
    for st in snap.stations:  # empty tanks: plenty of headroom
        for f in st.inventory:
            st.inventory[f] = 0.0
    snap.allocations = []
    store = Store()
    store.set_snapshot(snap)
    sim = FakeSim(snap)
    routes = [r for r in snap.routes if r.status == "AVAILABLE"]
    main = routes[0]
    alt = next(r for r in routes if r.destination_station_id == main.destination_station_id and r.id != main.id)
    rec = Recommendation(
        id=store.next_id("rec"), tick=snap.tick, updated_tick=snap.tick, station_id=main.destination_station_id,
        depot_id=main.source_depot_id, route_id=main.id, fuel="DIESEL", quantity=3000, reason="test",
        signals=[], constraints=[], impact={}, confidence=0.9,
        alternatives=[{"depot_id": alt.source_depot_id, "route_id": alt.id, "quantity": 2000, "note": ""}])
    store.recommendations[rec.id] = rec
    return DecisionService(store, sim), store, sim, rec  # type: ignore[arg-type]


async def test_double_approve_creates_one_allocation() -> None:
    svc, _, sim, rec = world()
    d = await svc.approve(rec.id, "op")
    assert rec.status == "submitted" and d.allocation_id == 1 and d.idempotency_key == f"fuelops-r{rec.id}-t{rec.tick}"
    with pytest.raises(DecisionError) as e:
        await svc.approve(rec.id, "op")
    assert e.value.code == "NOT_PENDING" and len(sim.bodies) == 1


async def test_old_updated_tick_is_rejected() -> None:
    svc, _, sim, rec = world()
    with pytest.raises(DecisionError) as e:
        await svc.approve(rec.id, "op", updated_tick=rec.updated_tick - 1)
    assert (e.value.status, e.value.code) == (409, "REC_CHANGED") and rec.status == "pending" and not sim.bodies


async def test_outage_freezes_then_retries_with_same_key_and_body() -> None:
    svc, store, sim, rec = world()
    sim.script = [SimUnavailable("down")]
    d = await svc.approve(rec.id, "op")
    assert rec.status == "approved" and d.error_code == "SIM_UNAVAILABLE"
    await svc.retry_frozen()  # next tick: sim is back
    assert rec.status == "submitted" and d.allocation_id == 1 and d.error_code is None
    assert sim.bodies[0] == sim.bodies[1]  # same key AND same body: no IDEMPOTENCY_KEY_MISMATCH, no duplicate


async def test_retry_finds_allocation_when_answer_was_lost() -> None:
    svc, store, sim, rec = world()
    sim.script = [SimUnavailable("timeout")]
    d = await svc.approve(rec.id, "op")
    assert store.snapshot is not None
    store.snapshot.allocations = [Allocation(
        id=42, idempotency_key=d.idempotency_key or "", source_depot_id=rec.depot_id,
        destination_station_id=rec.station_id, route_id=rec.route_id, fuel_type=rec.fuel,
        quantity=rec.quantity, created_tick=8, status="PENDING")]
    await svc.retry_frozen()
    assert rec.status == "submitted" and d.allocation_id == 42 and len(sim.bodies) == 1


async def test_route_disrupted_uses_alternative_with_new_key() -> None:
    svc, _, sim, rec = world()
    alt_route = rec.alternatives[0]["route_id"]
    sim.script = [SimDomainError(409, "ROUTE_DISRUPTED", "route is disrupted")]
    d = await svc.approve(rec.id, "op")
    assert rec.status == "submitted" and rec.route_id == alt_route
    assert sim.bodies[1]["idempotency_key"].endswith("-a1") and d.allocation_id == 1


async def test_recheck_blocks_disrupted_route_without_post() -> None:
    svc, store, sim, rec = world()
    assert store.snapshot is not None
    for r in store.snapshot.routes:
        if r.destination_station_id == rec.station_id:
            r.status = "DISRUPTED"
    d = await svc.approve(rec.id, "op")
    assert rec.status == "failed" and d.error_code == "PRECHECK_FAILED" and not sim.bodies


async def test_recheck_counts_in_transit_headroom() -> None:
    svc, store, sim, rec = world()
    snap = store.snapshot
    assert snap is not None
    st = snap.station(rec.station_id)
    assert st is not None
    cap = st.capacity["DIESEL"]
    snap.allocations = [Allocation(
        id=7, idempotency_key="other", source_depot_id=rec.depot_id, destination_station_id=rec.station_id,
        route_id=rec.route_id, fuel_type="DIESEL", quantity=cap - 1000, created_tick=8, status="IN_TRANSIT")]
    await svc.approve(rec.id, "op")
    assert sim.bodies[0]["quantity"] == 1000  # clamped to what fits once in-transit fuel arrives


async def test_dispatch_full_retries_next_tick() -> None:
    svc, _, sim, rec = world()
    sim.script = [SimDomainError(409, "DISPATCH_CAPACITY_EXCEEDED", "full")]
    d = await svc.approve(rec.id, "op")
    assert rec.status == "approved" and d.error_code == "DISPATCH_CAPACITY_EXCEEDED"
    await svc.retry_frozen()
    assert rec.status == "submitted" and sim.bodies[0] == sim.bodies[1]


async def test_insufficient_inventory_fails_with_reason() -> None:
    svc, _, sim, rec = world()
    sim.script = [SimDomainError(409, "INSUFFICIENT_INVENTORY", "depot is short")]
    d = await svc.approve(rec.id, "op")
    assert rec.status == "failed" and d.error_code == "INSUFFICIENT_INVENTORY" and "short" in (d.note or "")
    assert len(sim.bodies) == 1


async def test_every_step_is_audited() -> None:
    svc, store, sim, rec = world()
    await svc.approve(rec.id, "op")
    actions = [a["action"] for a in store.audit_queue]
    assert actions[-2:] == ["allocation.approve", "allocation.submitted"]
