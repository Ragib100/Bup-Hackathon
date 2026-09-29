"""Per-tick loop: snapshot → forecast → risk → detect → plan → explain → publish.
Woken by SSE tick events, and also runs every `refresh_interval_s` as a polling fallback.
Never dies: every step has a fallback, and simulator outages switch to degraded mode."""

import asyncio
import contextlib
import time

from app.config import settings
from app.decisions.service import DecisionService
from app.intel.detect import AlertIn, detect
from app.intel.explain import explain
from app.intel.forecast import Forecast, forecast
from app.intel.greedy import RecommendationIn, plan
from app.intel.risk import assess_risk
from app.obs.logging import log
from app.schemas import Recommendation
from app.sim.client import SimClient, SimError, SimInvalidResponse
from app.state.store import Store


class Engine:
    def __init__(self, store: Store, client: SimClient, decisions: DecisionService) -> None:
        self.store, self.client, self.decisions = store, client, decisions
        self.mode = settings.decision_mode
        self._wake = asyncio.Event()

    def wake(self) -> None:
        self._wake.set()

    async def run_forever(self) -> None:
        while True:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), timeout=settings.refresh_interval_s)
            self._wake.clear()
            try:
                await self.run_once()
            except Exception:  # noqa: BLE001 - the loop must survive anything
                log.exception("pipeline_crash")
                self.store.record_fallback("pipeline")

    async def run_once(self) -> None:
        store = self.store
        started = time.perf_counter()
        try:
            snap = await self.client.snapshot()
        except SimInvalidResponse as e:
            # sim answered but with garbage: keep last good snapshot, alert, don't flip to degraded
            log.warning("sim_invalid_response", error=str(e))
            store.record_fallback("sim_invalid_response")
            store.sync_alerts(store.snapshot.tick if store.snapshot else 0, [
                AlertIn("sim_invalid_response", "sim_invalid_response", "warning",
                        f"Simulator returned an invalid response, keeping last known state ({e})"),
            ])
            return
        except SimError as e:
            if not store.degraded:
                log.warning("degraded_mode_on", reason=str(e))
                store.publish("health.changed", {"status": "degraded"})
            store.degraded_reason = str(e)
            store.sync_alerts(store.snapshot.tick if store.snapshot else 0, [
                AlertIn("sim_degraded", "sim_degraded", "critical",
                        f"Simulator unreachable, showing last known state ({e})"),
            ])
            return
        prev = store.snapshot
        if store.degraded:
            log.info("degraded_mode_off")
            store.publish("health.changed", {"status": "ok"})
        if prev is not None and snap.tick < prev.tick:
            log.info("sim_reset_detected", old_tick=prev.tick, new_tick=snap.tick)
            store.reset_for_new_run()
        store.set_snapshot(snap)
        self.decisions.track()

        horizon = settings.forecast_horizon_ticks
        try:
            fcs = forecast(snap, horizon)
        except Exception:  # noqa: BLE001
            log.exception("fallback", component="forecast")
            store.record_fallback("forecast")
            fcs = {(s.id, f): Forecast([0.0] * horizon, [0.0] * horizon, "none")
                   for s in snap.stations for f in s.capacity}
        risks = assess_risk(snap, fcs)
        store.forecasts = fcs
        store.risks = {(r.station_id, r.fuel): r for r in risks}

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

        store.last_pipeline_ms = (time.perf_counter() - started) * 1000
        store.publish("state.updated", {"tick": snap.tick})

        if self.mode == "auto" and not snap.stale and self.client.breaker.state == "closed":
            for rec in list(store.recommendations.values()):
                if rec.status == "pending" and rec.confidence >= settings.auto_confidence_min:
                    await self.decisions.approve(rec.id, actor="auto", mode="auto")

    def _merge_recommendations(self, tick: int, planned: list[RecommendationIn]) -> None:
        """One pending recommendation per (station, fuel): refreshed in place each tick (stable id for
        the operator), expired as soon as the planner no longer needs it."""
        store, snap = self.store, self.store.snapshot
        assert snap is not None
        pending = {(r.station_id, r.fuel): r for r in store.recommendations.values() if r.status == "pending"}
        keep = set()
        for p in planned:
            text, source = explain(p, snap)
            fields = dict(station_id=p.station_id, depot_id=p.depot_id, route_id=p.route_id, fuel=p.fuel,
                          quantity=p.quantity, reason=p.reason, signals=p.signals, constraints=p.constraints,
                          impact=p.impact, confidence=p.confidence, alternatives=p.alternatives,
                          engine=p.engine, explanation=text, explanation_source=source)
            key = (p.station_id, p.fuel)
            keep.add(key)
            if key in pending:
                for k, v in fields.items():
                    setattr(pending[key], k, v)
            else:
                rec = Recommendation(id=store.next_id("rec"), tick=tick, **fields)
                store.recommendations[rec.id] = rec
                store.publish("recommendation.created", {"id": rec.id})
        for key, rec in pending.items():
            if key not in keep:
                rec.status = "expired"
        if len(store.recommendations) > 500:
            for rid in sorted(store.recommendations)[:100]:
                if store.recommendations[rid].status != "pending":
                    del store.recommendations[rid]
