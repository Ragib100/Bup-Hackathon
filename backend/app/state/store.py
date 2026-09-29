"""In-memory state (MVP). RG-03 adds Postgres persistence behind the same methods.
Keeps the last-known-good snapshot so the UI still works while the simulator is down."""

import asyncio
import json
import time
from collections import deque
from typing import Any

from app.intel.detect import AlertIn
from app.intel.forecast import Forecast
from app.intel.risk import Risk
from app.obs import metrics
from app.schemas import Alert, Decision, IncidentSummary, Recommendation, now
from app.sim.models import Snapshot


class Store:
    def __init__(self) -> None:
        self.snapshot: Snapshot | None = None
        self.snapshot_at: float | None = None
        self.degraded_reason: str | None = None
        self.forecasts: dict[tuple[str, str], Forecast] = {}
        self.risks: dict[tuple[str, str], Risk] = {}
        self.alerts: dict[int, Alert] = {}
        self.active_alert_keys: dict[str, int] = {}
        self.recommendations: dict[int, Recommendation] = {}
        self.decisions: deque[Decision] = deque(maxlen=500)
        self.first_seen_supply: dict[str, float] = {}
        self.fallbacks: dict[str, int] = {}
        self.rec_last_proposed: dict[int, tuple[int, float]] = {}  # rec id → (tick, monotonic s) last planned
        self.last_pipeline_ms: float | None = None
        self._ids = {"alert": 0, "rec": 0, "decision": 0}
        self.incident: IncidentSummary | None = None  # cached; regenerated when active alert ids change
        self.audit_queue: list[dict[str, Any]] = []  # flushed to audit_log by the repo
        self._subscribers: set[asyncio.Queue[str]] = set()

    def next_id(self, kind: str) -> int:
        self._ids[kind] += 1
        return self._ids[kind]

    @property
    def degraded(self) -> bool:
        return self.degraded_reason is not None

    # --- alerts -------------------------------------------------------------------------
    def _open(self, tick: int, a: AlertIn) -> Alert | None:
        if a.key in self.active_alert_keys:
            self.alerts[self.active_alert_keys[a.key]].message = a.message
            return None
        alert = Alert(id=self.next_id("alert"), tick=tick, type=a.type, severity=a.severity,
                      message=a.message, station_id=a.station_id, depot_id=a.depot_id,
                      route_id=a.route_id, fuel=a.fuel)
        self.alerts[alert.id] = alert
        metrics.record_alert(alert.type, alert.severity)
        self.active_alert_keys[a.key] = alert.id
        return alert

    def _resolve(self, key: str) -> None:
        if key in self.active_alert_keys:
            self.alerts[self.active_alert_keys.pop(key)].resolved_at = now()

    def sync_alerts(self, tick: int, active: list[AlertIn]) -> list[Alert]:
        """Detection alerts: `active` is the FULL set from this tick. Opens new ones, resolves vanished
        ones. System alerts (key starts with "sys:") are left alone; use set_system_alert for those."""
        created = [a for a in (self._open(tick, x) for x in active) if a is not None]
        seen = {a.key for a in active}
        for key in list(self.active_alert_keys):
            if key not in seen and not key.startswith("sys:"):
                self._resolve(key)
        if len(self.alerts) > 1000:
            for aid in sorted(self.alerts)[:200]:
                if self.alerts[aid].resolved_at:
                    del self.alerts[aid]
        return created

    def set_system_alert(self, key: str, alert: AlertIn | None, tick: int = 0) -> Alert | None:
        """Raise (alert given) or resolve (None) one system alert without touching the others."""
        assert key.startswith("sys:")
        if alert is None:
            self._resolve(key)
            return None
        alert.key = key
        return self._open(tick, alert)

    def reset_for_new_run(self) -> None:
        """Simulator was reset (tick went backwards): drop world-derived state, keep history."""
        for rec in self.recommendations.values():
            if rec.status in ("pending", "approved"):  # approved = frozen retry for the old world
                rec.status = "expired"
        for key in list(self.active_alert_keys):
            self.alerts[self.active_alert_keys.pop(key)].resolved_at = now()
        self.first_seen_supply.clear()

    def audit(self, actor: str, action: str, entity_type: str = "", entity_id: str = "",
              detail: dict[str, Any] | None = None) -> None:
        self.audit_queue.append({"actor": actor, "action": action, "entity_type": entity_type,
                                 "entity_id": entity_id, "detail": detail or {}})
        del self.audit_queue[:-1000]  # bounded if the DB is down for long

    def seed_ids(self, ids: dict[str, int]) -> None:
        """Continue numbering after what is already in the DB (ids must survive restarts)."""
        for k, v in ids.items():
            self._ids[k] = max(self._ids.get(k, 0), v)

    def record_fallback(self, component: str) -> None:
        self.fallbacks[component] = self.fallbacks.get(component, 0) + 1
        metrics.record_fallback(component)

    # --- pub/sub to UI -----------------------------------------------------------------
    def subscribe(self) -> asyncio.Queue[str]:
        q: asyncio.Queue[str] = asyncio.Queue(maxsize=100)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[str]) -> None:
        self._subscribers.discard(q)

    def publish(self, event: str, data: dict[str, Any]) -> None:
        msg = f"event: {event}\ndata: {json.dumps(data)}\n\n"
        for q in list(self._subscribers):
            try:
                q.put_nowait(msg)
            except asyncio.QueueFull:
                self._subscribers.discard(q)  # slow client; it will reconnect and refetch

    def set_snapshot(self, snap: Snapshot) -> None:
        self.snapshot, self.snapshot_at, self.degraded_reason = snap, time.time(), None
