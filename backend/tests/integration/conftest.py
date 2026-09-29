"""Shared setup for simulator integration tests (RG-07). Run: `uv run pytest -m sim` with the sim up
(`make sim-up`; SIM_BASE_URL overrides http://localhost:8000). These tests RESET the simulator.

Each test gets a fresh world: faults cleared, /admin/reset, /admin/pause, and our real Engine + SimClient +
DecisionService wired to it. Time only moves through `world.step()` (never wall-clock), so runs are
deterministic. /admin/* is used here on purpose: tests are the one place it's allowed."""

import os
from collections.abc import AsyncIterator

import httpx
import pytest

from app.decisions.service import DecisionService
from app.pipeline import Engine
from app.sim.client import SimClient
from app.state.store import Store

from .world import World

SIM = os.environ.get("SIM_BASE_URL", "http://localhost:8000")


async def _reset(admin: httpx.AsyncClient) -> None:
    for path in ("/admin/faults/clear", "/admin/reset", "/admin/pause"):
        (await admin.post(path)).raise_for_status()


@pytest.fixture
async def world() -> AsyncIterator[World]:
    async with httpx.AsyncClient(base_url=SIM, timeout=15) as admin:
        try:
            (await admin.get("/v1/health")).raise_for_status()
        except httpx.HTTPError as e:
            pytest.fail(f"Simulator not reachable at {SIM} ({type(e).__name__}). Start it: `make sim-up`")
        await _reset(admin)
        store, client = Store(), SimClient(SIM)
        decisions = DecisionService(store, client)
        engine = Engine(store, client, decisions)
        engine.mode = "manual"
        w = World(admin, engine, store, client, decisions)
        await w.run()
        try:
            yield w
        finally:
            await _reset(admin)  # leave the sim clean for the next test / person
            await client.close()
