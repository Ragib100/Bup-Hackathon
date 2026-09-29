"""Operator/auto decisions → the only domain writes to the simulator (RG-06).

approve: pin `updated_tick` (REC_CHANGED) → re-check against the latest snapshot → key saved BEFORE the
POST → POST /v1/allocations → Decision + audit row for every step.
* Sim unreachable (or dispatch full this tick): the rec stays `approved` and frozen (the pipeline never
  refreshes it) and `retry_frozen()` re-sends the SAME key + body each tick until 2xx → submitted or 4xx → failed.
* 409 mapping: ROUTE_DISRUPTED/DEPOT_CLOSED → next alternative route; ROUTE_CAPACITY_EXCEEDED → re-read the route
  and send what fits (the planner proposes the rest next tick); DISPATCH_CAPACITY_EXCEEDED → retry next tick;
  anything else (INSUFFICIENT_INVENTORY, DESTINATION_CAPACITY_EXCEEDED, …) → failed with the reason.
Every different body gets its own key (keys.py), so the sim can never answer IDEMPOTENCY_KEY_MISMATCH.
"""

import asyncio
import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from app.decisions.keys import allocation_key
from app.obs.logging import log
from app.obs.metrics import record_decision
from app.schemas import Decision, Recommendation
from app.sim.client import SimClient, SimDomainError, SimError
from app.sim.models import ACTIVE_ALLOCATION, Snapshot
from app.state.store import Store

if TYPE_CHECKING:
    from app.state.repo import Repo

MIN_QTY = 500.0  # same floor as the planner
SHIPPABLE_DEPOT = {"OPEN", "CONSTRAINED"}
NEXT_ROUTE = {"ROUTE_DISRUPTED", "DEPOT_CLOSED"}
RETRY_NEXT_TICK = {"DISPATCH_CAPACITY_EXCEEDED"}
SPLIT = {"ROUTE_CAPACITY_EXCEEDED"}
Outcome = Literal["done", "next", "split"]


class DecisionError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


@dataclass
class Candidate:
    depot_id: str
    route_id: str
    quantity: float


def recheck(snap: Snapshot, station_id: str, fuel: str, c: Candidate) -> tuple[float, str | None]:
    """Is this shipment still valid right now? Returns (quantity that fits, None) or (0, why not).
    Mirrors the simulator's 409 rules and also counts in-transit fuel (the sim does not)."""
    route, st, dp = snap.route(c.route_id), snap.station(station_id), snap.depot(c.depot_id)
    if route is None or route.source_depot_id != c.depot_id or route.destination_station_id != station_id:
        return 0.0, f"route {c.route_id} does not connect {c.depot_id} to {station_id}"
    if route.status != "AVAILABLE":
        return 0.0, f"route {route.id} is {route.status}"
    if st is None or st.status != "OPEN":
        return 0.0, f"station {station_id} is {st.status if st else 'unknown'}"
    if dp is None or dp.status not in SHIPPABLE_DEPOT:
        return 0.0, f"depot {c.depot_id} is {dp.status if dp else 'unknown'}"
    active = [a for a in snap.allocations if a.status in ACTIVE_ALLOCATION]
    limits = {
        "approved quantity": c.quantity,
        "route max shipment": route.max_shipment,
        "depot stock": dp.inventory.get(fuel, 0.0),
        "depot dispatch left": dp.dispatch_capacity_per_tick
        - sum(a.quantity for a in active if a.status == "PENDING" and a.source_depot_id == dp.id),
        "station headroom": st.capacity.get(fuel, 0.0) - st.inventory.get(fuel, 0.0)
        - sum(a.quantity for a in active if a.destination_station_id == station_id and a.fuel_type == fuel),
    }
    binding = min(limits, key=lambda k: limits[k])
    qty = math.floor(max(limits[binding], 0.0) / 100) * 100
    if qty < MIN_QTY:
        return 0.0, f"{binding} only {max(limits[binding], 0.0):,.0f} L"
    return float(qty), None


class DecisionService:
    def __init__(self, store: Store, client: SimClient, repo: "Repo | None" = None) -> None:
        self.store, self.client, self.repo = store, client, repo
        self._lock = asyncio.Lock()  # serializes submits: no double allocation on double click

    # --- approve -------------------------------------------------------------------------
    async def approve(self, rec_id: int, actor: str, mode: str = "manual",
                      updated_tick: int | None = None) -> Decision:
        async with self._lock:
            rec = self.store.recommendations.get(rec_id)
            if rec is None:
                raise DecisionError(404, "NOT_FOUND", "Recommendation not found")
            if rec.status != "pending":
                raise DecisionError(409, "NOT_PENDING", f"Recommendation is {rec.status}")
            if updated_tick is not None and updated_tick != rec.updated_tick:
                raise DecisionError(409, "REC_CHANGED",
                                    f"Recommendation was refreshed at tick {rec.updated_tick}; review it again")
            snap = self.store.snapshot
            if snap is None:
                raise DecisionError(503, "NO_DATA", "No simulator snapshot yet")
            decision = Decision(id=self.store.next_id("decision"), recommendation_id=rec.id, actor=actor,
                                mode="auto" if mode == "auto" else "manual", action="approve")
            self.store.decisions.appendleft(decision)
            rec.status = "approved"  # frozen from here on: the pipeline only refreshes pending recs
            self._audit(decision, "allocation.approve", rec, {"updated_tick": rec.updated_tick})

            candidates = [Candidate(rec.depot_id, rec.route_id, rec.quantity)] + [
                Candidate(a["depot_id"], a["route_id"], float(a["quantity"]))
                for a in rec.alternatives if {"depot_id", "route_id", "quantity"} <= a.keys()]
            await self._submit_first(rec, decision, snap, candidates)
            self._done(rec, decision, "approve")
            return decision

    async def _submit_first(self, rec: Recommendation, decision: Decision, snap: Snapshot,
                            candidates: list[Candidate]) -> None:
        problems: list[str] = []
        last_code = "PRECHECK_FAILED"
        attempt = 0
        queue = list(candidates)
        split_done = False
        while queue:
            c = queue.pop(0)
            qty, problem = recheck(snap, rec.station_id, rec.fuel, c)
            if problem:
                problems.append(problem)
                continue
            rec.depot_id, rec.route_id, rec.quantity = c.depot_id, c.route_id, qty  # rec == body from now on
            decision.idempotency_key = allocation_key(rec.id, rec.updated_tick, attempt)
            attempt += 1
            await self._persist()  # key is on disk before the sim ever sees it
            outcome, code, message = await self._post(rec, decision)
            if outcome == "done":
                return
            last_code = code
            problems.append(f"{c.route_id}: {code} {message}".strip())
            if outcome == "split" and not split_done:
                split_done = True
                max_ship = await self._fresh_max_shipment(c.route_id)
                if max_ship is not None:
                    queue.insert(0, Candidate(c.depot_id, c.route_id, min(qty, max_ship)))
        self._fail(rec, decision, last_code, "; ".join(problems) or "no feasible route")

    async def _fresh_max_shipment(self, route_id: str) -> float | None:
        try:
            return next((r.max_shipment for r in await self.client.routes() if r.id == route_id), None)
        except SimError:
            return None

    def _body(self, rec: Recommendation, key: str) -> dict[str, Any]:
        return {"idempotency_key": key, "source_depot_id": rec.depot_id, "destination_station_id": rec.station_id,
                "route_id": rec.route_id, "fuel_type": rec.fuel, "quantity": rec.quantity}

    async def _post(self, rec: Recommendation, decision: Decision) -> tuple[Outcome, str, str]:
        """One POST. Returns ("done", …) when the rec reached submitted/failed/frozen,
        ("next"|"split", code, message) when the caller should try another body."""
        assert decision.idempotency_key is not None
        body = self._body(rec, decision.idempotency_key)
        try:
            alloc = await self.client.create_allocation(body)
        except SimDomainError as e:
            if e.code in RETRY_NEXT_TICK:
                self._freeze(rec, decision, e.code, "depot dispatch is full this tick; retrying next tick")
                return "done", e.code, e.message
            if e.code in NEXT_ROUTE:
                return "next", e.code, e.message
            if e.code in SPLIT:
                return "split", e.code, e.message
            self._fail(rec, decision, e.code, e.message)
            return "done", e.code, e.message
        except SimError as e:  # unreachable / breaker open / garbage 2xx: same key + body is safe to replay
            self._freeze(rec, decision, "SIM_UNAVAILABLE", f"will retry with the same key ({e})")
            return "done", "SIM_UNAVAILABLE", str(e)
        rec.status = "submitted"
        decision.allocation_id, decision.allocation_status = alloc.id, alloc.status
        decision.error_code = decision.note = None
        self._audit(decision, "allocation.submitted", rec, {**body, "allocation_id": alloc.id})
        return "done", "", ""

    def _freeze(self, rec: Recommendation, decision: Decision, code: str, note: str) -> None:
        rec.status = "approved"
        decision.error_code, decision.note = code, note
        self._audit(decision, "allocation.deferred", rec, {"code": code, "note": note[:300]})

    def _fail(self, rec: Recommendation, decision: Decision, code: str, note: str) -> None:
        rec.status = "failed"
        decision.error_code, decision.note = code, note[:500]
        self._audit(decision, "allocation.failed", rec, {"code": code, "note": note[:300]})

    # --- frozen retries (called by the pipeline every tick) ------------------------------------
    async def retry_frozen(self) -> None:
        """Re-send approved-but-unsubmitted recs with the SAME key + body until the sim gives a final answer."""
        frozen = [r for r in self.store.recommendations.values() if r.status == "approved"]
        if not frozen:
            return
        async with self._lock:
            snap = self.store.snapshot
            by_key = {a.idempotency_key: a for a in snap.allocations} if snap else {}
            for rec in frozen:
                if rec.status != "approved" or self.client.breaker.state == "open":
                    continue
                decision = self._approve_decision(rec.id)
                if decision is None or decision.idempotency_key is None:
                    rec.status = "failed"  # no key was saved, so nothing can have been sent
                    continue
                if (alloc := by_key.get(decision.idempotency_key)) is not None:  # POST landed, answer was lost
                    rec.status = "submitted"
                    decision.allocation_id, decision.allocation_status = alloc.id, alloc.status
                    decision.error_code = decision.note = None
                    self._audit(decision, "allocation.submitted", rec, {"allocation_id": alloc.id, "found": True})
                else:
                    outcome, code, message = await self._post(rec, decision)
                    if outcome != "done":  # route changed while we waited: give up, the planner re-plans
                        self._fail(rec, decision, code, message)
                if rec.status != "approved":
                    self._done(rec, decision, "retry")

    def _approve_decision(self, rec_id: int) -> Decision | None:
        return next((d for d in self.store.decisions if d.recommendation_id == rec_id and d.action == "approve"),
                    None)

    # --- helpers ---------------------------------------------------------------------------
    async def _persist(self) -> None:
        if self.repo is not None:
            await self.repo.flush(self.store)

    def _audit(self, decision: Decision, action: str, rec: Recommendation, detail: dict[str, Any]) -> None:
        self.store.audit(decision.actor, action, "recommendation", str(rec.id), {
            "decision_id": decision.id, "mode": decision.mode, "idempotency_key": decision.idempotency_key,
            **detail})

    def _done(self, rec: Recommendation, decision: Decision, action: str) -> None:
        result = decision.error_code or "ok"
        record_decision(decision.mode, action, result)
        log.info("decision", action=action, rec_id=rec.id, mode=decision.mode, actor=decision.actor,
                 status=rec.status, allocation_id=decision.allocation_id, error=decision.error_code)
        self.store.publish("decision.updated", {"id": decision.id})

    # --- reject / cancel / track -----------------------------------------------------------
    async def reject(self, rec_id: int, actor: str, reason: str) -> Decision:
        async with self._lock:
            rec = self.store.recommendations.get(rec_id)
            if rec is None:
                raise DecisionError(404, "NOT_FOUND", "Recommendation not found")
            if rec.status != "pending":
                raise DecisionError(409, "NOT_PENDING", f"Recommendation is {rec.status}")
            rec.status = "rejected"
            decision = Decision(id=self.store.next_id("decision"), recommendation_id=rec.id, actor=actor,
                                mode="manual", action="reject", note=reason or None)
            self.store.decisions.appendleft(decision)
            self._audit(decision, "recommendation.reject", rec, {"reason": reason})
            self._done(rec, decision, "reject")
            return decision

    async def cancel(self, allocation_id: int, actor: str) -> Decision:
        try:
            alloc = await self.client.cancel_allocation(allocation_id)
        except SimDomainError as e:
            raise DecisionError(e.status, e.code, e.message) from e
        except SimError as e:
            raise DecisionError(503, "SIM_UNAVAILABLE", str(e)) from e
        approve = next((d for d in self.store.decisions
                        if d.allocation_id == allocation_id and d.action == "approve"), None)
        decision = Decision(id=self.store.next_id("decision"),
                            recommendation_id=approve.recommendation_id if approve else None, actor=actor,
                            mode="manual", action="cancel", allocation_id=allocation_id,
                            allocation_status=alloc.status)
        if approve is not None:
            approve.allocation_status = alloc.status
        record_decision("manual", "cancel", "ok")
        self.store.decisions.appendleft(decision)
        self.store.audit(actor, "allocation.cancel", "allocation", str(allocation_id),
                         {"decision_id": decision.id, "status": alloc.status})
        self.store.publish("decision.updated", {"id": decision.id})
        return decision

    def track(self) -> None:
        """Refresh allocation lifecycle on decisions from the latest snapshot (audited on every change)."""
        snap = self.store.snapshot
        if snap is None:
            return
        by_id = {a.id: a for a in snap.allocations}
        for d in self.store.decisions:
            a = by_id.get(d.allocation_id) if d.allocation_id is not None else None
            if a is not None and d.allocation_status != a.status and d.action == "approve":
                self.store.audit("system", "allocation.status", "allocation", str(a.id), {
                    "decision_id": d.id, "from": d.allocation_status, "to": a.status,
                    "failure_reason": a.failure_reason})
                d.allocation_status = a.status
                self.store.publish("decision.updated", {"id": d.id})
            elif a is not None:
                d.allocation_status = a.status
