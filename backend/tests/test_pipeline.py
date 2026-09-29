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
