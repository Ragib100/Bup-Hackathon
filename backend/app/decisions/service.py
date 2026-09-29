"""Operator/auto decisions → the only domain writes to the simulator."""

import asyncio

from app.obs.logging import log
from app.obs.metrics import record_decision
from app.schemas import Decision
from app.sim.client import SimClient, SimDomainError, SimUnavailable
from app.state.store import Store


class DecisionError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


class DecisionService:
    def __init__(self, store: Store, client: SimClient) -> None:
        self.store, self.client = store, client
        self._lock = asyncio.Lock()  # serializes submits: no double allocation on double click

    async def approve(self, rec_id: int, actor: str, mode: str = "manual") -> Decision:
        async with self._lock:
            rec = self.store.recommendations.get(rec_id)
            if rec is None:
                raise DecisionError(404, "NOT_FOUND", "Recommendation not found")
            if rec.status != "pending":
                raise DecisionError(409, "NOT_PENDING", f"Recommendation is {rec.status}")
            key = f"fuelops-r{rec.id}-t{rec.tick}"
            decision = Decision(id=self.store.next_id("decision"), recommendation_id=rec.id, actor=actor,
                                mode=mode, action="approve", idempotency_key=key)
            self.store.decisions.appendleft(decision)  # persisted before the POST
            rec.status = "approved"
            body = {
                "idempotency_key": key, "source_depot_id": rec.depot_id,
                "destination_station_id": rec.station_id, "route_id": rec.route_id,
                "fuel_type": rec.fuel, "quantity": rec.quantity,
            }
            try:
                alloc = await self.client.create_allocation(body)
            except SimDomainError as e:
                decision.error_code, decision.note = e.code, e.message
                rec.status = "failed"
            except SimUnavailable as e:
                decision.error_code, decision.note = "SIM_UNAVAILABLE", str(e)
                rec.status = "pending"  # safe to retry later with the same key
            else:
                decision.allocation_id, decision.allocation_status = alloc.id, alloc.status
                rec.status = "submitted"
            record_decision(mode, "approve", decision.error_code or "ok")
            log.info("decision", action="approve", rec_id=rec.id, mode=mode, actor=actor,
                     allocation_id=decision.allocation_id, error=decision.error_code)
            self.store.audit(actor, "allocation.approve", "recommendation", str(rec.id), {
                **body, "mode": mode, "allocation_id": decision.allocation_id, "error": decision.error_code})
            self.store.publish("decision.updated", {"id": decision.id})
            return decision

    async def reject(self, rec_id: int, actor: str, reason: str) -> Decision:
        rec = self.store.recommendations.get(rec_id)
        if rec is None:
            raise DecisionError(404, "NOT_FOUND", "Recommendation not found")
        if rec.status != "pending":
            raise DecisionError(409, "NOT_PENDING", f"Recommendation is {rec.status}")
        rec.status = "rejected"
        decision = Decision(id=self.store.next_id("decision"), recommendation_id=rec.id, actor=actor,
                            mode="manual", action="reject", note=reason or None)
        self.store.decisions.appendleft(decision)
        record_decision("manual", "reject", "ok")
        log.info("decision", action="reject", rec_id=rec.id, actor=actor)
        self.store.audit(actor, "recommendation.reject", "recommendation", str(rec.id), {"reason": reason})
        self.store.publish("decision.updated", {"id": decision.id})
        return decision

    async def cancel(self, allocation_id: int, actor: str) -> Decision:
        decision = Decision(id=self.store.next_id("decision"), recommendation_id=None, actor=actor,
                            mode="manual", action="cancel", allocation_id=allocation_id)
        try:
            alloc = await self.client.cancel_allocation(allocation_id)
            decision.allocation_status = alloc.status
        except SimDomainError as e:
            raise DecisionError(e.status, e.code, e.message) from e
        except SimUnavailable as e:
            raise DecisionError(503, "SIM_UNAVAILABLE", str(e)) from e
        record_decision("manual", "cancel", "ok")
        self.store.decisions.appendleft(decision)
        self.store.audit(actor, "allocation.cancel", "allocation", str(allocation_id),
                         {"status": decision.allocation_status})
        self.store.publish("decision.updated", {"id": decision.id})
        return decision

    def track(self) -> None:
        """Refresh allocation lifecycle on decisions from the latest snapshot."""
        snap = self.store.snapshot
        if snap is None:
            return
        by_id = {a.id: a.status for a in snap.allocations}
        for d in self.store.decisions:
            if d.allocation_id in by_id and d.allocation_status != by_id[d.allocation_id]:
                d.allocation_status = by_id[d.allocation_id]
