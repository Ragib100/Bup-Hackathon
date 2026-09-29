"""API types. Must match docs/CONTRACTS.md §2 exactly."""

from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Alert(BaseModel):
    id: int
    tick: int
    created_at: str = Field(default_factory=now)
    resolved_at: str | None = None
    type: str
    severity: Literal["info", "warning", "critical"]
    station_id: str | None = None
    depot_id: str | None = None
    route_id: str | None = None
    fuel: str | None = None
    message: str


class Recommendation(BaseModel):
    id: int
    tick: int
    updated_tick: int = 0  # tick of the last in-place refresh (approve can pin it: REC_CHANGED in RG-06)
    created_at: str = Field(default_factory=now)
    status: Literal["pending", "approved", "rejected", "submitted", "failed", "expired"] = "pending"
    station_id: str
    depot_id: str
    route_id: str
    fuel: str
    quantity: float
    reason: str
    signals: list[dict[str, Any]]
    constraints: list[str]
    impact: dict[str, float | None]
    confidence: float
    alternatives: list[dict[str, Any]]
    engine: Literal["lp", "greedy"] = "greedy"
    explanation: str = ""
    explanation_source: Literal["llm", "template"] = "template"


class Decision(BaseModel):
    id: int
    recommendation_id: int | None
    created_at: str = Field(default_factory=now)
    actor: str
    mode: Literal["manual", "auto"]
    action: Literal["approve", "reject", "cancel"]
    allocation_id: int | None = None
    idempotency_key: str | None = None
    allocation_status: str | None = None
    error_code: str | None = None
    note: str | None = None


class ApproveBody(BaseModel):
    updated_tick: int | None = Field(default=None, ge=0)  # the version the operator reviewed (REC_CHANGED)


class RejectBody(BaseModel):
    reason: str = Field(default="", max_length=300)


class ModeBody(BaseModel):
    mode: Literal["manual", "auto"]


class IncidentSummary(BaseModel):
    tick: int
    alert_ids: list[int]
    text: str
    source: Literal["llm", "template"]
    generated_at: str = Field(default_factory=now)
