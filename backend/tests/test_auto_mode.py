"""Auto mode gate (RG-07): what gets submitted without a human, and when auto pauses. No simulator needed."""

import json
from pathlib import Path
from typing import Any

import pytest

from app.config import settings
from app.decisions.service import DecisionError
from app.pipeline import Engine
from app.schemas import Recommendation
from app.sim.models import Snapshot
from app.state.store import Store

SNAP = json.loads((Path(__file__).parent / "fixtures" / "snapshot_t8.json").read_text())


class Breaker:
    state = "closed"


class FakeClient:
    def __init__(self) -> None:
        self.breaker = Breaker()
        self.stale = False


class FakeDecisions:
    def __init__(self) -> None:
        self.approved: list[tuple[int, str, int | None]] = []
        self.fail_with: DecisionError | None = None

    async def approve(self, rec_id: int, actor: str, mode: str = "manual", updated_tick: int | None = None) -> Any:
        if self.fail_with:
            raise self.fail_with
        self.approved.append((rec_id, mode, updated_tick))


def rec(rec_id: int, confidence: float, status: str = "pending") -> Recommendation:
    return Recommendation(
        id=rec_id,
        tick=8,
        updated_tick=8,
        status=status,
        station_id="s",
        depot_id="d",  # type: ignore[arg-type]
        route_id="r",
        fuel="DIESEL",
        quantity=1000,
        reason="x",
        signals=[],
        constraints=[],
        impact={},
        confidence=confidence,
        alternatives=[],
    )


def make(mode: str = "auto") -> tuple[Engine, Store, FakeClient, FakeDecisions, Snapshot]:
    store, client, decisions = Store(), FakeClient(), FakeDecisions()
    engine = Engine(store, client, decisions)  # type: ignore[arg-type]
    engine.mode = mode
    for r in (rec(1, 0.9), rec(2, settings.auto_confidence_min), rec(3, 0.3), rec(4, 0.95, status="rejected")):
        store.recommendations[r.id] = r
    return engine, store, client, decisions, Snapshot.model_validate(SNAP)


async def test_auto_submits_only_confident_pending_recs() -> None:
    engine, store, _, decisions, snap = make()
    await engine._auto_approve(snap)
    assert decisions.approved == [(1, "auto", 8), (2, "auto", 8)]  # rec 3 low confidence, rec 4 not pending
    assert engine.auto_blocked is None


async def test_manual_mode_submits_nothing() -> None:
    engine, _, _, decisions, snap = make(mode="manual")
    await engine._auto_approve(snap)
    assert decisions.approved == [] and engine.auto_blocked is None


@pytest.mark.parametrize("cause", ["stale", "breaker_open", "breaker_half_open", "degraded"])
async def test_untrusted_data_pauses_auto(cause: str) -> None:
    engine, store, client, decisions, snap = make()
    if cause == "stale":
        snap.stale = True
    elif cause.startswith("breaker"):
        client.breaker.state = cause.removeprefix("breaker_")
    else:
        store.degraded_reason = "SimUnavailable"
    await engine._auto_approve(snap)
    assert decisions.approved == [] and engine.auto_blocked
    assert [a["action"] for a in store.audit_queue] == ["auto_paused"]


async def test_pause_and_resume_are_audited_once() -> None:
    engine, store, _, decisions, snap = make()
    snap.stale = True
    for _ in range(3):  # stays paused for 3 ticks: one audit row, not three
        await engine._auto_approve(snap)
    snap.stale = False
    await engine._auto_approve(snap)
    assert [a["action"] for a in store.audit_queue] == ["auto_paused", "auto_resumed"]
    assert len(decisions.approved) == 2


async def test_decision_error_does_not_stop_the_loop() -> None:
    engine, _, _, decisions, snap = make()
    decisions.fail_with = DecisionError(409, "NOT_PENDING", "operator was faster")
    await engine._auto_approve(snap)  # must not raise
