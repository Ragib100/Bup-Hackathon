"""Repo against a real Postgres (compose: `make infra-up`). Skipped automatically if unreachable.
Uses a throwaway database `fuelops_test` so it never touches real data."""

import json
from collections.abc import AsyncIterator
from pathlib import Path

import asyncpg
import pytest

from app.config import settings
from app.db.models import Base
from app.intel.detect import AlertIn
from app.schemas import Decision
from app.sim.models import Snapshot
from app.state.repo import Repo
from app.state.store import Store

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "snapshot_t8.json").read_text())
TEST_DB = "fuelops_test"


@pytest.fixture
async def repo() -> AsyncIterator[Repo]:
    if not settings.db_enabled:
        pytest.skip("no POSTGRES_PASSWORD in .env")
    try:
        conn = await asyncpg.connect(host=settings.postgres_host, port=settings.postgres_port,
                                     user=settings.postgres_user, password=settings.postgres_password,
                                     database=settings.postgres_db, timeout=2)
    except (OSError, asyncpg.PostgresError) as e:
        pytest.skip(f"postgres not reachable ({type(e).__name__}); run `make infra-up`")
    if not await conn.fetchval("SELECT 1 FROM pg_database WHERE datname=$1", TEST_DB):
        await conn.execute(f'CREATE DATABASE "{TEST_DB}"')
    await conn.close()
    r = Repo(settings.database_url.rsplit("/", 1)[0] + "/" + TEST_DB)
    async with r.engine.begin() as c:
        await c.run_sync(Base.metadata.drop_all)
        await c.run_sync(Base.metadata.create_all)
    yield r
    await r.close()


def filled_store() -> Store:
    s = Store()
    s.set_snapshot(Snapshot.model_validate(FIXTURE))
    s.sync_alerts(8, [AlertIn("stockout:x:DIESEL", "stockout_risk", "critical", "x runs dry")])
    s.decisions.appendleft(Decision(id=s.next_id("decision"), recommendation_id=None, actor="t",
                                    mode="manual", action="cancel"))
    s.audit("t", "test.action", "thing", "1", {"k": "v"})
    return s


async def test_flush_then_restore_roundtrip(repo: Repo) -> None:
    s = filled_store()
    await repo.flush(s)
    assert repo.ok and s.audit_queue == []

    fresh = Store()
    await repo.restore(fresh)
    assert fresh.snapshot is not None and fresh.snapshot.tick == 8
    assert fresh.snapshot.demand_history == []  # history is not stored (lives in the sim)
    assert len(fresh.decisions) == 1 and len(fresh.alerts) == 1
    assert fresh.next_id("alert") == 2 and fresh.next_id("decision") == 2  # ids continue after restart


async def test_unchanged_rows_are_not_rewritten(repo: Repo) -> None:
    s = filled_store()
    await repo.flush(s)
    saved = dict(repo._saved)
    await repo.flush(s)  # nothing changed → no-op
    assert repo._saved == saved
    alert = next(iter(s.alerts.values()))
    alert.message = "changed"
    await repo.flush(s)
    assert repo._saved[("alert", alert.id)] != saved[("alert", alert.id)]


async def test_db_down_is_survivable() -> None:
    r = Repo("postgresql+asyncpg://nobody:wrong@127.0.0.1:1/none", timeout_s=1)
    s = filled_store()
    await r.flush(s)  # must not raise
    assert not r.ok and s.audit_queue  # audit kept for the next successful flush
    await r.close()
