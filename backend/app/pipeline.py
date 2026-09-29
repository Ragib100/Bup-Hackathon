"""Per-tick loop: snapshot → forecast → risk → detect → plan → explain → publish → save.

Triggers:
  * SSE `simulation.tick` wakes the loop immediately (stream connected).
  * Stream down: poll the cheap GET /v1/instance every 2s and run only when the tick changed.
  * Always: a full refresh at least every `refresh_interval_s` (catches changes while PAUSED).
Never dies: every step has a fallback; simulator outages switch to degraded mode (last-known-good).
"""

import asyncio
import contextlib
import time
from collections.abc import Callable

from app.config import settings
from app.decisions.service import DecisionError, DecisionService
from app.intel.detect import AlertIn, detect
from app.intel.explain import explain, get_explainer, summarize_incident
from app.intel.forecast import Forecast, forecast
from app.intel.greedy import RecommendationIn
from app.intel.optimize import plan
from app.intel.risk import Risk, assess_risk
from app.obs import metrics
from app.obs.logging import log
from app.schemas import IncidentSummary, Recommendation
from app.sim.client import SimClient, SimError, SimInvalidResponse
from app.sim.models import Snapshot
from app.state.repo import Repo
from app.state.store import Store

POLL_INTERVAL_S = 2.0
LIVE_REFRESH_S = 10.0  # with SSE up, ticks wake us; this only catches changes while PAUSED
SYS_DEGRADED, SYS_INVALID = "sys:sim_degraded", "sys:sim_invalid_response"


REC_GRACE_TICKS = 8  # a card stays at least 8 ticks (2 sim hours) after the planner last proposed it …
REC_GRACE_S = 60.0  # … and at least 60 real seconds, so an operator can read it at any sim speed


def _materially_changed(cur: Recommendation, new: RecommendationIn) -> bool:
    """Only a different shipment is a new version; numbers drift a little every tick and the operator
    should not get REC_CHANGED for that (approve re-checks and clamps the quantity anyway)."""
    return (cur.depot_id, cur.route_id) != (new.depot_id, new.route_id) or \
        abs(cur.quantity - new.quantity) >= max(500.0, 0.1 * cur.quantity)


class Engine:
    def __init__(
        self, store: Store, client: SimClient, decisions: DecisionService,
        repo: Repo | None = None, stream_connected: Callable[[], bool] = lambda: False,
    ) -> None:
        self.store, self.client, self.decisions, self.repo = store, client, decisions, repo
        self.stream_connected = stream_connected
        self.mode = settings.decision_mode
        self.runs = 0
        self._wake = asyncio.Event()
        self._last_full = 0.0
        self._incident_task: asyncio.Task[None] | None = None
        self.auto_blocked: str | None = None  # why auto mode is paused right now (None = not paused)

    def wake(self) -> None:
        self._wake.set()

    async def run_forever(self) -> None:
        while True:
            live = self.stream_connected()
            timeout = LIVE_REFRESH_S if live else POLL_INTERVAL_S
            woke = False
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), timeout=timeout)
                woke = True
            self._wake.clear()
            try:
                if woke or live or await self._should_poll_run():
                    await self.run_once()
            except Exception:  # noqa: BLE001 - the loop must survive anything
                log.exception("pipeline_crash")
                self.store.record_fallback("pipeline")

    async def _should_poll_run(self) -> bool:
        """Polling fallback: cheap tick check instead of 10 requests every 2s."""
        store = self.store
        if store.degraded or store.snapshot is None or time.monotonic() - self._last_full > settings.refresh_interval_s:
            return True
        try:
            return (await self.client.instance()).tick != store.snapshot.tick
        except SimError:
            return True  # let run_once handle degraded mode

    async def run_once(self) -> None:
        store = self.store
        started = time.perf_counter()
        self._last_full = time.monotonic()
        tick_now = store.snapshot.tick if store.snapshot else 0
        if self.client.breaker.state == "open" and store.degraded:
            # Breaker open: every call would be rejected locally anyway. Don't spin through 10 rejections
            # per SSE tick; wait for half-open, when run_once probes the simulator again.
            await self._save()
            return
        try:
            snap = await self.client.snapshot()
        except SimInvalidResponse as e:
            # sim answered, but with garbage: keep last good snapshot, alert, don't flip to degraded
            log.warning("sim_invalid_response", error=str(e))
            store.record_fallback("sim_invalid_response")
            store.set_system_alert(SYS_INVALID, AlertIn(
                "", "sim_invalid_response", "warning",
                f"Simulator returned an invalid response, keeping last known state ({e})"), tick_now)
            await self._save()
            return
        except SimError as e:
            if not store.degraded:
                log.warning("degraded_mode_on", reason=str(e))
                store.audit("system", "degraded_mode_on", detail={"reason": str(e)})
                store.publish("health.changed", {"status": "degraded"})
            store.degraded_reason = str(e)
            store.set_system_alert(SYS_DEGRADED, AlertIn(
                "", "sim_degraded", "critical", f"Simulator unreachable, showing last known state ({e})"), tick_now)
            await self._save()
            return

        prev = store.snapshot
        if store.degraded:
            log.info("degraded_mode_off", down_reason=store.degraded_reason)
            store.audit("system", "degraded_mode_off")
            store.publish("health.changed", {"status": "ok"})
        store.set_system_alert(SYS_DEGRADED, None)
        store.set_system_alert(SYS_INVALID, None)
        if prev is not None and snap.tick < prev.tick:
            log.info("sim_reset_detected", old_tick=prev.tick, new_tick=snap.tick)
            store.audit("system", "sim_reset_detected", detail={"old_tick": prev.tick, "new_tick": snap.tick})
            store.reset_for_new_run()
        store.set_snapshot(snap)
        self.decisions.track()
        await self.decisions.retry_frozen()

        fcs, risks = self._intel(snap)
        metrics.observe_forecast(snap, fcs)
        created = store.sync_alerts(snap.tick, detect(snap, risks, fcs, store.first_seen_supply))
        for a in created:
            log.info("alert", type=a.type, severity=a.severity, message=a.message)
            store.publish("alert.created", {"id": a.id})

        try:
            planned = plan(snap, risks, fcs)
        except Exception:  # noqa: BLE001
            log.exception("fallback", component="planner")
            store.record_fallback("planner")
            planned = []
        self._merge_recommendations(snap.tick, planned)
        llm = get_explainer()
        if llm is not None:  # LLM texts arrive in the background; the template stays until then
            llm.apply(list(store.recommendations.values()), snap,
                      on_update=lambda rec: store.publish("state.updated", {"tick": store.snapshot.tick
                                                                              if store.snapshot else 0}))

        store.last_pipeline_ms = (time.perf_counter() - started) * 1000
        for rec in store.recommendations.values():
            if rec.status == "pending" and rec.updated_tick == snap.tick:
                metrics.REC_CONFIDENCE.observe(rec.confidence)
        self.runs += 1
        new_tick = prev is None or snap.tick != prev.tick
        (log.info if new_tick else log.debug)(
            "pipeline_run", tick=snap.tick, ms=round(store.last_pipeline_ms, 1), stale=snap.stale,
            pending=sum(r.status == "pending" for r in store.recommendations.values()),
            alerts=len(store.active_alert_keys))
        store.publish("state.updated", {"tick": snap.tick})

        await self._auto_approve(snap)
        await self._save()

    def auto_block_reason(self, snap: Snapshot) -> str | None:
        """Why auto mode may not submit right now (None = it may). Low-confidence recs are handled per rec."""
        if self.mode != "auto":
            return None
        if snap.stale:
            return "simulator data is stale"
        if self.client.breaker.state != "closed":
            return f"simulator circuit breaker {self.client.breaker.state}"
        if self.store.degraded:
            return "degraded mode"
        return None

    async def _auto_approve(self, snap: Snapshot) -> None:
        """Auto mode: submit pending recs with confidence ≥ AUTO_CONFIDENCE_MIN, only when the data can be
        trusted. Everything else stays pending for a human."""
        if self.mode != "auto":
            self.auto_blocked = None
            return
        blocked = self.auto_block_reason(snap)
        if blocked != self.auto_blocked:  # log/audit only when the reason changes, not every tick
            if blocked:
                log.warning("auto_paused", reason=blocked)
                self.store.audit("system", "auto_paused", detail={"reason": blocked})
            elif self.auto_blocked is not None:
                log.info("auto_resumed")
                self.store.audit("system", "auto_resumed")
            self.auto_blocked = blocked
        if blocked:
            return
        for rec in list(self.store.recommendations.values()):
            if rec.status != "pending" or rec.confidence < settings.auto_confidence_min:
                continue  # low confidence: needs human review, stays pending
            try:
                await self.decisions.approve(rec.id, actor="auto", mode="auto", updated_tick=rec.updated_tick)
            except DecisionError as e:  # e.g. an operator decided it in the meantime
                log.info("auto_approve_skipped", rec_id=rec.id, code=e.code)

    def _intel(self, snap: Snapshot) -> tuple[dict[tuple[str, str], Forecast], list[Risk]]:
        store, horizon = self.store, settings.forecast_horizon_ticks
        try:
            fcs = forecast(snap, horizon)
        except Exception:  # noqa: BLE001
            log.exception("fallback", component="forecast")
            store.record_fallback("forecast")
            fcs = {(s.id, f): Forecast([0.0] * horizon, [0.0] * horizon, "none")
                   for s in snap.stations for f in s.capacity}
        try:
            risks = assess_risk(snap, fcs)
        except Exception:  # noqa: BLE001
            log.exception("fallback", component="risk")
            store.record_fallback("risk")
            risks = []
        store.forecasts = fcs
        store.risks = {(r.station_id, r.fuel): r for r in risks}
        return fcs, risks

    def _refresh_incident(self) -> None:
        """Regenerate the incident summary in the background when the set of active alerts changes.
        The LLM version (SA-05) may take seconds, so it never runs on the tick path."""
        store = self.store
        ids = sorted(store.active_alert_keys.values())
        busy = self._incident_task is not None and not self._incident_task.done()
        if busy or (store.incident is not None and store.incident.alert_ids == ids):
            return
        self._incident_task = asyncio.create_task(self._summarize(ids))

    async def _summarize(self, ids: list[int]) -> None:
        store = self.store
        alerts = [store.alerts[i] for i in ids if i in store.alerts]
        try:
            text, source = await asyncio.to_thread(summarize_incident, alerts, store.snapshot)
        except Exception:  # noqa: BLE001
            log.exception("fallback", component="incident_summary")
            store.record_fallback("incident_summary")
            text, source = f"{len(alerts)} active alerts.", "template"
        store.incident = IncidentSummary(tick=store.snapshot.tick if store.snapshot else 0, alert_ids=ids,
                                         text=text, source=source)

    async def _save(self) -> None:
        ms = self.store.last_pipeline_ms
        metrics.observe_tick(self.store, self.client, self.repo, self.stream_connected(),
                             ms / 1000 if ms is not None else None)
        self._refresh_incident()
        if self.repo is not None:
            await self.repo.flush(self.store)

    def _should_expire(self, rec: Recommendation, tick: int, now_s: float) -> bool:
        """The planner can skip a pair for a tick (risk near a threshold, depot capacity taken by a more urgent
        station). At sim speed that made cards blink in and out. Keep a card for a grace period after it was
        last proposed; drop it at once only when the station no longer needs fuel (risk back to ok).
        Approving a kept card is safe: approve re-checks against the live world first."""
        risk = self.store.risks.get((rec.station_id, rec.fuel))
        if risk is None or risk.level == "ok":
            return True
        last_tick, last_s = self.store.rec_last_proposed.get(rec.id, (rec.updated_tick, now_s))
        if tick < last_tick:  # sim reset
            return True
        return tick - last_tick >= REC_GRACE_TICKS and now_s - last_s >= REC_GRACE_S

    def _merge_recommendations(self, tick: int, planned: list[RecommendationIn]) -> None:
        """One pending recommendation per (station, fuel): refreshed in place each tick (stable id for
        the operator), expired as soon as the planner no longer needs it."""
        store, snap = self.store, self.store.snapshot
        assert snap is not None
        pending = {(r.station_id, r.fuel): r for r in store.recommendations.values() if r.status == "pending"}
        # approved = frozen submit being retried: don't propose a second shipment for the same need
        frozen = {(r.station_id, r.fuel) for r in store.recommendations.values() if r.status == "approved"}
        keep = set()
        for p in planned:
            if (p.station_id, p.fuel) in frozen:
                continue
            try:
                text, source = explain(p, snap)
            except Exception:  # noqa: BLE001
                store.record_fallback("explain")
                text, source = p.reason, "template"
            fields = dict(station_id=p.station_id, depot_id=p.depot_id, route_id=p.route_id, fuel=p.fuel,
                          quantity=p.quantity, reason=p.reason, signals=p.signals, constraints=p.constraints,
                          impact=p.impact, confidence=p.confidence, alternatives=p.alternatives,
                          engine=p.engine, explanation=text, explanation_source=source)
            key = (p.station_id, p.fuel)
            keep.add(key)
            if key in pending:
                cur = pending[key]
                if _materially_changed(cur, p):  # new version → an approve of the old one gets REC_CHANGED
                    cur.updated_tick = tick
                for k, v in fields.items():
                    setattr(cur, k, v)
            else:
                rec = Recommendation(id=store.next_id("rec"), tick=tick, updated_tick=tick, **fields)
                store.recommendations[rec.id] = rec
                store.publish("recommendation.created", {"id": rec.id})
        now_s = time.monotonic()
        for key in keep:
            if key in pending:
                store.rec_last_proposed[pending[key].id] = (tick, now_s)
        for rec in store.recommendations.values():
            if rec.status == "pending" and (rec.station_id, rec.fuel) in keep:
                store.rec_last_proposed.setdefault(rec.id, (tick, now_s))
        for key, rec in pending.items():
            if key not in keep and self._should_expire(rec, tick, now_s):
                rec.status = "expired"
                store.rec_last_proposed.pop(rec.id, None)
        if len(store.rec_last_proposed) > 1000:  # approved/rejected ones never come back
            live = {r.id for r in store.recommendations.values() if r.status == "pending"}
            store.rec_last_proposed = {i: v for i, v in store.rec_last_proposed.items() if i in live}
        if len(store.recommendations) > 500:
            for rid in sorted(store.recommendations)[:100]:
                if store.recommendations[rid].status != "pending":
                    del store.recommendations[rid]
