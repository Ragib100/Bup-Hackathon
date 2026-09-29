"""REST + SSE for the operator UI. Shapes follow docs/CONTRACTS.md.
Roles: GETs → `reader` (login only if AUTH_READS), decisions → operator, settings → admin."""

import asyncio
import time
from collections.abc import AsyncIterator
from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse

from app.api.deps import Admin, Operator, rate_limit, reader
from app.decisions.service import DecisionError
from app.intel.explain import summarize_incident
from app.obs import metrics
from app.obs.requests import RequestStats
from app.schemas import Alert, ApproveBody, Decision, IncidentSummary, ModeBody, Recommendation, RejectBody
from app.sim.client import SimError
from app.sim.models import ACTIVE_ALLOCATION

router = APIRouter(prefix="/api")
READ = [Depends(reader)]
DECIDE = [Depends(rate_limit("decide", 30, 60))]


def _ctx(request: Request) -> Any:
    return request.app.state


def _err(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status)


def _db_status(s: Any) -> dict[str, Any]:
    repo = s.repo
    if repo is None:
        return {"status": "degraded", "detail": "disabled: in-memory only (set POSTGRES_PASSWORD)"}
    return {"status": "ok"} if repo.ok else {"status": "degraded", "detail": f"unreachable ({repo.last_error})"}


SIM_PROBE_TTL_S = 2.0
_sim_probe: dict[str, Any] = {"at": 0.0, "error": None}
_sim_probe_lock = asyncio.Lock()


async def _probe_sim(client: Any) -> None:
    """One shared /v1/health call per 2 s, whatever the traffic (SA-07: a probe per request
    queued up on the single-worker sim under 100 VUs → 3 s timeouts → false 'sim down')."""
    async with _sim_probe_lock:
        if time.monotonic() - _sim_probe["at"] >= SIM_PROBE_TTL_S:
            try:
                await client.health()
                _sim_probe["error"] = None
            except Exception as e:  # noqa: BLE001
                _sim_probe["error"] = e
            _sim_probe["at"] = time.monotonic()
    if _sim_probe["error"] is not None:
        raise _sim_probe["error"]


@router.get("/health")
async def health(request: Request) -> dict[str, Any]:
    s = _ctx(request)
    store, client = s.store, s.client
    stats: RequestStats = s.stats
    try:
        await _probe_sim(client)
        stream = "live stream" if s.listener.connected else "stream down, polling every 2s"
        sim = {"status": "degraded" if store.degraded or client.stale else "ok",
               "detail": store.degraded_reason or ("stale data" if client.stale else stream)}
    except Exception as e:  # noqa: BLE001
        sim = {"status": "down", "detail": type(e).__name__}
    age = time.time() - store.snapshot_at if store.snapshot_at else None
    fresh = age is not None and age < 30
    components: dict[str, dict[str, Any]] = {
        "backend": {"status": "ok"},
        "database": _db_status(s),
        "simulator": sim,
        "forecast": {"status": "ok" if fresh and not store.fallbacks.get("forecast") else "degraded",
                     "detail": f"last run {store.last_pipeline_ms:.0f} ms" if store.last_pipeline_ms else None},
        "decision_engine": {"status": "ok" if fresh else "degraded",
                            "detail": f"mode {s.engine.mode}"
                            + (f" (auto paused: {s.engine.auto_blocked})" if s.engine.auto_blocked else "")
                            + f", fallbacks {sum(store.fallbacks.values())}"},
    }
    statuses = {c["status"] for c in components.values()}
    overall = "down" if sim["status"] == "down" and store.snapshot is None else (
        "ok" if statuses == {"ok"} else "degraded")
    return {
        "status": overall, "components": components,
        "p95_ms": round(stats.p95_ms(), 1), "error_rate": round(stats.error_rate(), 4),
        "sim_tick": store.snapshot.tick if store.snapshot else None,
        "stale": client.stale, "breaker": client.breaker.state,
    }


@router.get("/state", dependencies=READ)
async def state(request: Request) -> Any:
    store = _ctx(request).store
    snap = store.snapshot
    if snap is None:
        return _err(503, "NO_DATA", store.degraded_reason or "Waiting for first simulator snapshot")
    stations = []
    for st in snap.stations:
        risk = {}
        for fuel in st.capacity:
            r = store.risks.get((st.id, fuel))
            risk[fuel] = {"hours_to_stockout": r.hours_to_stockout if r else None,
                          "p_stockout": r.p_stockout if r else 0.0, "level": r.level if r else "ok"}
        stations.append({**st.model_dump(), "risk": risk})
    return {
        "tick": snap.tick, "sim_time": snap.instance.sim_time, "sim_status": snap.instance.status,
        "stale": snap.stale, "degraded": store.degraded,
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(store.snapshot_at)),
        "depots": [d.model_dump() for d in snap.depots], "stations": stations,
        "routes": [r.model_dump() for r in snap.routes],
        "supply_arrivals": [a.model_dump() for a in snap.supply_arrivals if a.status != "ARRIVED"],
        "events": [e.model_dump() for e in snap.events], "metrics": snap.metrics.model_dump(),
        "in_transit": [a.model_dump() for a in snap.allocations if a.status in ACTIVE_ALLOCATION],
    }


@router.get("/stations/{station_id}/forecast", dependencies=READ)
async def station_forecast(request: Request, station_id: str, fuel: str = Query(...)) -> Any:
    s = _ctx(request)
    snap = s.store.snapshot
    fc, risk = s.store.forecasts.get((station_id, fuel)), s.store.risks.get((station_id, fuel))
    if snap is None or fc is None or risk is None:
        return _err(404, "NOT_FOUND", "Unknown station/fuel or no data yet")
    try:
        rows = await s.client.demand_history(station_id=station_id, limit=3 * 96)
    except SimError:
        rows = [r for r in snap.demand_history if r.station_id == station_id]
    history = sorted(({"tick": r.tick, "demand": r.demand_liters, "served": r.served_liters,
                       "unmet": r.unmet_liters} for r in rows if r.fuel_type == fuel), key=lambda x: x["tick"])
    # fc.mean[k] is demand row T+k; risk.projected[k] is the inventory at tick T+k+1, after that row.
    rows_ahead = range(snap.tick, snap.tick + len(fc.mean))
    return {
        "station_id": station_id, "fuel": fuel, "history": history,
        "forecast": [{"tick": t, "mean": m, "lo": max(m - 1.28 * sd, 0), "hi": m + 1.28 * sd}
                     for t, m, sd in zip(rows_ahead, fc.mean, fc.std, strict=True)],
        "projection": [{"tick": t + 1, "inventory": v} for t, v in zip(rows_ahead, risk.projected, strict=True)],
        "model": {"source": "model" if "+" in fc.model else "baseline", "version": fc.model,
                  "mae": metrics.last_mae},
        "risk": {k: v for k, v in asdict(risk).items() if k != "projected"},
    }


@router.get("/alerts", response_model=list[Alert], dependencies=READ)
async def alerts(request: Request, active: bool = True, limit: int = Query(100, le=500)) -> list[Alert]:
    items = sorted(_ctx(request).store.alerts.values(), key=lambda a: a.id, reverse=True)
    return [a for a in items if not active or a.resolved_at is None][:limit]


@router.get("/incidents/summary", response_model=IncidentSummary, dependencies=READ)
async def incident_summary(request: Request) -> IncidentSummary:
    """Cached summary of the active alerts (regenerated off the tick path when they change)."""
    store = _ctx(request).store
    if store.incident is not None:
        return store.incident  # type: ignore[no-any-return]
    ids = sorted(store.active_alert_keys.values())
    text, source = summarize_incident([store.alerts[i] for i in ids], store.snapshot)
    return IncidentSummary(tick=store.snapshot.tick if store.snapshot else 0, alert_ids=ids,
                           text=text, source=source)


@router.get("/recommendations", response_model=list[Recommendation], dependencies=READ)
async def recommendations(request: Request, status: str | None = "pending") -> list[Recommendation]:
    items = sorted(_ctx(request).store.recommendations.values(),
                   key=lambda r: (r.impact.get("hours_before") or 1e9, -r.id))
    return [r for r in items if status in (None, "all") or r.status == status]


@router.post("/recommendations/{rec_id}/approve", response_model=Decision, dependencies=DECIDE)
async def approve(request: Request, rec_id: int, me: Operator, body: ApproveBody | None = None) -> Any:
    try:
        d = await _ctx(request).decisions.approve(rec_id, actor=me.username,
                                                  updated_tick=body.updated_tick if body else None)
    except DecisionError as e:
        return _err(e.status, e.code, e.message)
    _ctx(request).engine.wake()
    return d


@router.post("/recommendations/{rec_id}/reject", response_model=Decision, dependencies=DECIDE)
async def reject(request: Request, rec_id: int, body: RejectBody, me: Operator) -> Any:
    try:
        return await _ctx(request).decisions.reject(rec_id, actor=me.username, reason=body.reason)
    except DecisionError as e:
        return _err(e.status, e.code, e.message)


@router.post("/allocations/{allocation_id}/cancel", response_model=Decision, dependencies=DECIDE)
async def cancel(request: Request, allocation_id: int, me: Operator) -> Any:
    try:
        d = await _ctx(request).decisions.cancel(allocation_id, actor=me.username)
    except DecisionError as e:
        return _err(e.status, e.code, e.message)
    _ctx(request).engine.wake()
    return d


@router.get("/decisions", response_model=list[Decision], dependencies=READ)
async def decisions(request: Request, limit: int = Query(50, le=500)) -> list[Decision]:
    return list(_ctx(request).store.decisions)[:limit]


@router.get("/settings/mode", dependencies=READ)
async def get_mode(request: Request) -> dict[str, str]:
    return {"mode": _ctx(request).engine.mode}


@router.put("/settings/mode")
async def set_mode(request: Request, body: ModeBody, me: Admin) -> dict[str, str]:
    _ctx(request).engine.mode = body.mode
    _ctx(request).store.audit(me.username, "settings.mode", "settings", "mode", {"mode": body.mode})
    return {"mode": body.mode}


@router.get("/stream", dependencies=READ)
async def stream(request: Request) -> StreamingResponse:
    store = _ctx(request).store

    async def events() -> AsyncIterator[str]:
        q = store.subscribe()
        try:
            yield ": connected\n\n"
            while not await request.is_disconnected():
                try:
                    yield await asyncio.wait_for(q.get(), timeout=15)
                except TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            store.unsubscribe(q)

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
