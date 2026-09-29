"""Test harness for simulator integration tests (RG-07): our real backend pieces wired to a live sim."""

from dataclasses import dataclass
from typing import Any

import httpx

from app.decisions.service import DecisionService
from app.pipeline import Engine
from app.schemas import Recommendation
from app.sim.client import SimClient
from app.sim.models import Snapshot
from app.state.store import Store


@dataclass
class World:
    admin: httpx.AsyncClient
    engine: Engine
    store: Store
    client: SimClient
    decisions: DecisionService

    @property
    def snap(self) -> Snapshot:
        assert self.store.snapshot is not None
        return self.store.snapshot

    async def run(self) -> Snapshot:
        """One pipeline run against the current sim state (what the backend does on every tick)."""
        await self.engine.run_once()
        return self.snap

    async def step(self, n: int = 1) -> Snapshot:
        for _ in range(n):
            (await self.admin.post("/admin/step")).raise_for_status()
        return await self.run()

    async def event(self, type_: str, start_tick: int, duration_ticks: int, **parameters: Any) -> None:
        body = {"type": type_, "start_tick": start_tick, "duration_ticks": duration_ticks, "parameters": parameters}
        (await self.admin.post("/admin/events", json=body)).raise_for_status()

    async def fault(self, type_: str, duration_seconds: int = 120, **parameters: Any) -> None:
        body = {"type": type_, "duration_seconds": duration_seconds, "parameters": parameters}
        (await self.admin.post("/admin/faults", json=body)).raise_for_status()

    async def clear_faults(self) -> None:
        (await self.admin.post("/admin/faults/clear")).raise_for_status()

    def pending(self) -> list[Recommendation]:
        return [r for r in self.store.recommendations.values() if r.status == "pending"]

    def active_alert_types(self) -> set[str]:
        return {a.type for a in self.store.alerts.values() if a.resolved_at is None}
