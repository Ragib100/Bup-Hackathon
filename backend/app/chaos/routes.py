"""Admin-only chaos panel (SA-06): validated proxy to the simulator's /admin/events|faults|faults/clear.
Only for demos and self-tests, never used by the decision path. Every call is audited (who, what, result).
Entity ids are checked against the live world (never hard-coded), so a judge's scenario works too."""

from typing import Any, Literal

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.api.deps import Admin, rate_limit
from app.obs.logging import log
from app.sim.client import SimDomainError, SimError
from app.sim.models import Fuel

router = APIRouter(prefix="/api/chaos", tags=["chaos"])
CHAOS = [Depends(rate_limit("chaos", 30, 60))]

EventType = Literal["demand_spike", "route_disruption", "station_outage", "depot_constraint",
                    "shipment_delay", "supply_shortfall"]
FaultType = Literal["latency", "unavailable", "error_rate", "stale_data", "stream_disconnect"]

# which parameters each type accepts (docs/SIMULATOR.md "Admin"); anything else → 422
EVENT_PARAMS: dict[str, set[str]] = {
    "demand_spike": {"multiplier", "station_ids", "region_ids"},
    "route_disruption": {"route_ids"},
    "station_outage": {"station_ids"},
    "depot_constraint": {"depot_ids"},
    "shipment_delay": {"delay_ticks", "depot_ids", "fuel_types"},
    "supply_shortfall": {"factor", "depot_ids", "fuel_types"},
}
FAULT_PARAMS: dict[str, set[str]] = {"latency": {"delay_ms"}, "error_rate": {"rate"}}
Ids = list[str] | None


class EventParams(BaseModel):
    model_config = ConfigDict(extra="forbid")
    multiplier: float | None = Field(None, gt=0, le=10)
    delay_ticks: int | None = Field(None, ge=1, le=96)
    factor: float | None = Field(None, ge=0, le=1)
    station_ids: Ids = Field(None, max_length=50)
    region_ids: Ids = Field(None, max_length=50)
    route_ids: Ids = Field(None, max_length=50)
    depot_ids: Ids = Field(None, max_length=50)
    fuel_types: list[Fuel] | None = Field(None, max_length=3)


class EventBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: EventType
    start_tick: int | None = Field(None, ge=0, description="default: the current tick")
    duration_ticks: int = Field(4, ge=1, le=960)
    parameters: EventParams = Field(default_factory=EventParams)

    @model_validator(mode="after")
    def _params_fit_type(self) -> "EventBody":
        extra = self.parameters.model_fields_set - EVENT_PARAMS[self.type]
        if extra:
            raise ValueError(f"{self.type} does not take {sorted(extra)}")
        return self


class FaultParams(BaseModel):
    model_config = ConfigDict(extra="forbid")
    delay_ms: int | None = Field(None, ge=1, le=10_000)
    rate: float | None = Field(None, gt=0, le=1)


class FaultBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: FaultType
    duration_seconds: int = Field(60, ge=1, le=3600)
    parameters: FaultParams = Field(default_factory=FaultParams)

    @model_validator(mode="after")
    def _params_fit_type(self) -> "FaultBody":
        extra = self.parameters.model_fields_set - FAULT_PARAMS.get(self.type, set())
        if extra:
            raise ValueError(f"{self.type} does not take {sorted(extra)}")
        return self


def _err(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status)


def _unknown_ids(request: Request, p: EventParams) -> str | None:
    """Ids must exist in the current world (read from the sim, never hard-coded)."""
    snap = request.app.state.store.snapshot
    if snap is None:
        return None  # no snapshot yet: let the simulator judge
    known = {"station_ids": {s.id for s in snap.stations}, "region_ids": {r.id for r in snap.regions},
             "route_ids": {r.id for r in snap.routes}, "depot_ids": {d.id for d in snap.depots}}
    bad = [i for field, ids in known.items() for i in (getattr(p, field) or []) if i not in ids]
    return f"unknown ids: {bad}" if bad else None


async def _call(request: Request, me: Any, action: str, method: str, path: str,
                body: dict[str, Any] | None = None) -> Any:
    store = request.app.state.store
    try:
        result = await request.app.state.client.admin(method, path, body)
    except SimDomainError as e:
        store.audit(me.username, action, "simulator", path, {"body": body, "error": e.code})
        return _err(422 if e.status == 422 else e.status, e.code, e.message)
    except SimError as e:
        store.audit(me.username, action, "simulator", path, {"body": body, "error": "SIM_UNAVAILABLE"})
        return _err(503, "SIM_UNAVAILABLE", str(e))
    store.audit(me.username, action, "simulator", path, {"body": body, "result": result})
    log.info("chaos", action=action, actor=me.username, type=(body or {}).get("type"))
    request.app.state.engine.wake()  # show the effect right away
    return result


@router.post("/event", dependencies=CHAOS)
async def event(request: Request, body: EventBody, me: Admin) -> Any:
    if (why := _unknown_ids(request, body.parameters)) is not None:
        return _err(422, "VALIDATION_ERROR", why)
    snap = request.app.state.store.snapshot
    payload = body.model_dump(mode="json", exclude_none=True)
    payload["parameters"] = body.parameters.model_dump(mode="json", exclude_none=True)
    payload.setdefault("start_tick", snap.tick if snap else 0)
    return await _call(request, me, "chaos.event", "POST", "/admin/events", payload)


@router.post("/fault", dependencies=CHAOS)
async def fault(request: Request, body: FaultBody, me: Admin) -> Any:
    payload = body.model_dump(mode="json")
    payload["parameters"] = body.parameters.model_dump(mode="json", exclude_none=True)
    return await _call(request, me, "chaos.fault", "POST", "/admin/faults", payload)


@router.post("/clear", dependencies=CHAOS)
async def clear(request: Request, me: Admin) -> Any:
    return await _call(request, me, "chaos.clear", "POST", "/admin/faults/clear")


@router.get("/status")
async def status(request: Request, me: Admin) -> Any:
    """Active faults + events for the chaos panel."""
    client = request.app.state.client
    try:
        faults, events = await client.admin("GET", "/admin/faults"), await client.admin("GET", "/admin/events")
    except SimError as e:
        return _err(503, "SIM_UNAVAILABLE", str(e))
    return {"faults": [f for f in faults if isinstance(f, dict) and f.get("active")],
            "events": [e for e in events if isinstance(e, dict) and e.get("status") in (None, "ACTIVE", "SCHEDULED")]}
