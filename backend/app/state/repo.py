"""Postgres persistence behind the in-memory Store. Best effort, never on the critical path:
if the DB is down the backend keeps working in-memory, health shows `database: degraded`,
and the next successful flush catches up (alerts/recs/decisions are upserted by id)."""

import asyncio
import hashlib
from typing import Any

from pydantic import BaseModel, ValidationError
from sqlalchemy import delete, func, select, text
from sqlalchemy.dialects.postgresql import insert

from app.db.models import AlertRow, AuditRow, DecisionRow, RecommendationRow, SnapshotRow
from app.db.session import make_engine, make_sessionmaker
from app.obs.logging import log
from app.schemas import Alert, Decision, Recommendation
from app.sim.models import Snapshot
from app.state.store import Store


def _digest(m: BaseModel) -> str:
    return hashlib.blake2b(m.model_dump_json().encode(), digest_size=12).hexdigest()


class Repo:
    def __init__(self, url: str, timeout_s: float = 2.0, snapshot_keep: int = 5000) -> None:
        self.engine = make_engine(url)
        self.sessions = make_sessionmaker(self.engine)
        self.timeout_s, self.snapshot_keep = timeout_s, snapshot_keep
        self.ok = False
        self.last_error: str | None = None
        self._saved: dict[tuple[str, int], str] = {}  # (kind, id) -> digest last written
        self._last_tick: int | None = None
        self._saves = 0
        self._flush_lock = asyncio.Lock()  # pipeline and decisions both flush; never write the audit queue twice

    async def close(self) -> None:
        await self.engine.dispose()

    def _fail(self, where: str, e: Exception) -> None:
        if self.ok or self.last_error is None:
            log.warning("db_unavailable", where=where, error=f"{type(e).__name__}: {e}"[:300])
        self.ok, self.last_error = False, f"{type(e).__name__}"

    async def ping(self) -> bool:
        try:
            async with asyncio.timeout(self.timeout_s), self.sessions() as s:
                await s.execute(text("SELECT 1"))
            if not self.ok:
                log.info("db_available")
            self.ok, self.last_error = True, None
        except Exception as e:  # noqa: BLE001
            self._fail("ping", e)
        return self.ok

    # --- startup ------------------------------------------------------------------------
    async def restore(self, store: Store) -> None:
        """Seed id counters, last-known-good snapshot and recent history into the store."""
        try:
            async with asyncio.timeout(self.timeout_s * 3), self.sessions() as s:
                ids = {
                    "alert": (await s.scalar(select(func.max(AlertRow.id)))) or 0,
                    "rec": (await s.scalar(select(func.max(RecommendationRow.id)))) or 0,
                    "decision": (await s.scalar(select(func.max(DecisionRow.id)))) or 0,
                }
                snap_row = await s.scalar(select(SnapshotRow).order_by(SnapshotRow.id.desc()).limit(1))
                decisions = (await s.scalars(select(DecisionRow).order_by(DecisionRow.id.desc()).limit(500))).all()
                recs = (await s.scalars(
                    select(RecommendationRow).order_by(RecommendationRow.id.desc()).limit(200))).all()
                alerts = (await s.scalars(select(AlertRow).where(AlertRow.active).limit(500))).all()
        except Exception as e:  # noqa: BLE001
            self._fail("restore", e)
            return
        self.ok = True
        store.seed_ids(ids)  # ids first: even if a row below is unreadable, numbering stays unique
        try:
            self._apply(store, snap_row, decisions, recs, alerts)
        except ValidationError as e:  # e.g. a row written by an older version; start fresh, don't crash
            log.warning("db_restore_skipped", error=str(e)[:300])
            return
        log.info("db_restored", ids=ids, snapshot_tick=self._last_tick, decisions=len(decisions))

    def _apply(self, store: Store, snap_row: Any, decisions: Any, recs: Any, alerts: Any) -> None:
        if snap_row is not None and store.snapshot is None:
            store.snapshot = Snapshot.model_validate(snap_row.data)
            store.snapshot_at = snap_row.created_at.timestamp()
            self._last_tick = snap_row.tick
        for d in reversed(decisions):
            store.decisions.appendleft(Decision.model_validate(d.data))
        for r in recs:
            rec = Recommendation.model_validate(r.data)
            if rec.status == "pending":
                rec.status = "expired"  # the world moved on while we were down; the planner re-proposes
            store.recommendations[rec.id] = rec
        for a in alerts:  # conditions are re-detected on the next tick; old ones get resolved then
            alert = Alert.model_validate(a.data)
            store.alerts[alert.id] = alert

    # --- per-tick flush -----------------------------------------------------------------
    async def flush(self, store: Store) -> None:
        """Write what changed since the last flush. Called by the pipeline after every run and by
        decisions right before a POST (the idempotency key must be on disk first)."""
        async with self._flush_lock:
            await self._flush(store)

    async def _flush(self, store: Store) -> None:
        snap = store.snapshot
        rows: dict[str, list[dict[str, Any]]] = {"alert": [], "rec": [], "decision": []}
        pending_digests: dict[tuple[str, int], str] = {}

        def collect(kind: str, items: Any, to_row: Any) -> None:
            for m in items:
                key, dg = (kind, m.id), _digest(m)
                if self._saved.get(key) != dg:
                    rows[kind].append(to_row(m))
                    pending_digests[key] = dg

        collect("alert", store.alerts.values(), lambda a: {
            "id": a.id, "tick": a.tick, "type": a.type, "active": a.resolved_at is None, "data": a.model_dump()})
        collect("rec", store.recommendations.values(), lambda r: {
            "id": r.id, "tick": r.tick, "status": r.status, "station_id": r.station_id, "fuel": r.fuel,
            "quantity": r.quantity, "data": r.model_dump()})
        collect("decision", store.decisions, lambda d: {
            "id": d.id, "recommendation_id": d.recommendation_id, "action": d.action, "actor": d.actor,
            "allocation_id": d.allocation_id, "idempotency_key": d.idempotency_key, "data": d.model_dump()})
        audit = list(store.audit_queue)
        new_snapshot = snap is not None and snap.tick != self._last_tick

        if not (new_snapshot or audit or any(rows.values())):
            return
        try:
            async with asyncio.timeout(self.timeout_s), self.sessions() as s, s.begin():
                if new_snapshot and snap is not None:
                    data = snap.model_dump(exclude={"demand_history"})  # history lives in the sim; keep rows small
                    await s.execute(insert(SnapshotRow).values(tick=snap.tick, stale=snap.stale, data=data))
                for kind, table in (("alert", AlertRow), ("rec", RecommendationRow), ("decision", DecisionRow)):
                    if rows[kind]:
                        stmt = insert(table).values(rows[kind])
                        cols = {c: stmt.excluded[c] for c in rows[kind][0] if c != "id"}
                        await s.execute(stmt.on_conflict_do_update(index_elements=["id"], set_=cols))
                if audit:
                    await s.execute(insert(AuditRow).values(audit))
                self._saves += 1
                if self._saves % 200 == 0:  # keep the snapshot table bounded
                    cutoff = select(SnapshotRow.id).order_by(SnapshotRow.id.desc()).offset(self.snapshot_keep).limit(1)
                    await s.execute(delete(SnapshotRow).where(SnapshotRow.id <= cutoff.scalar_subquery()))
        except Exception as e:  # noqa: BLE001
            self._fail("flush", e)
            return
        if not self.ok:
            log.info("db_available")
        self.ok, self.last_error = True, None
        self._saved.update(pending_digests)
        del store.audit_queue[:len(audit)]
        if new_snapshot and snap is not None:
            self._last_tick = snap.tick
