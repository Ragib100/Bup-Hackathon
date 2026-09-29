"""SA-06: admin-only chaos proxy. Every event/fault type validates and reaches /admin, viewer → 403,
bad ids/params → 422, every call is audited."""

from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.test_api import _running_app, assert_error, login

EVENTS: list[dict[str, Any]] = [
    {"type": "demand_spike", "duration_ticks": 24, "parameters": {"multiplier": 1.8, "region_ids": ["region-dhaka"]}},
    {"type": "route_disruption", "parameters": {"route_ids": ["route-gazipur-mirpur"]}},
    {"type": "station_outage", "parameters": {"station_ids": ["station-tongi"]}},
    {"type": "depot_constraint", "parameters": {"depot_ids": ["depot-patiya"]}},
    {"type": "shipment_delay", "parameters": {"delay_ticks": 8, "depot_ids": ["depot-patiya"],
                                             "fuel_types": ["DIESEL"]}},
    {"type": "supply_shortfall", "parameters": {"factor": 0.5}},
]
FAULTS: list[dict[str, Any]] = [
    {"type": "latency", "duration_seconds": 30, "parameters": {"delay_ms": 500}},
    {"type": "unavailable", "duration_seconds": 30},
    {"type": "error_rate", "duration_seconds": 60, "parameters": {"rate": 0.5}},
    {"type": "stale_data", "duration_seconds": 30},
    {"type": "stream_disconnect", "duration_seconds": 60},
]


class AdminCalls:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, Any]] = []

    async def __call__(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        self.calls.append((method, path, body))
        return [] if method == "GET" else {"id": len(self.calls), **(body or {})}


@pytest.fixture
async def client() -> TestClient:
    c = await _running_app()
    c.app.state.client.admin = AdminCalls()  # type: ignore[attr-defined]
    return c


def calls(client: TestClient) -> list[tuple[str, str, Any]]:
    return client.app.state.client.admin.calls  # type: ignore[attr-defined,no-any-return]


async def test_viewer_and_operator_are_forbidden(client: TestClient) -> None:
    assert_error(client.post("/api/chaos/clear"), 401, "UNAUTHORIZED")
    for role in ("viewer", "operator"):
        login(client, role)
        assert_error(client.post("/api/chaos/event", json=EVENTS[0]), 403, "FORBIDDEN")
        assert_error(client.post("/api/chaos/fault", json=FAULTS[0]), 403, "FORBIDDEN")
        assert_error(client.post("/api/chaos/clear"), 403, "FORBIDDEN")
    assert calls(client) == []


async def test_admin_can_inject_every_event_and_fault(client: TestClient) -> None:
    login(client, "admin")
    tick = client.app.state.store.snapshot.tick  # type: ignore[attr-defined]
    for body in EVENTS:
        r = client.post("/api/chaos/event", json=body)
        assert r.status_code == 200, r.text
    for body in FAULTS:
        assert client.post("/api/chaos/fault", json=body).status_code == 200
    assert client.post("/api/chaos/clear").status_code == 200
    paths = [p for _, p, _ in calls(client)]
    assert paths == ["/admin/events"] * 6 + ["/admin/faults"] * 5 + ["/admin/faults/clear"]
    first = calls(client)[0][2]
    assert first["start_tick"] == tick and first["parameters"] == {"multiplier": 1.8, "region_ids": ["region-dhaka"]}
    audit = [a["action"] for a in client.app.state.store.audit_queue]  # type: ignore[attr-defined]
    assert audit.count("chaos.event") == 6 and audit.count("chaos.fault") == 5 and "chaos.clear" in audit


@pytest.mark.parametrize("body", [
    {"type": "meteor_strike", "parameters": {}},  # unknown type
    {"type": "route_disruption", "parameters": {"multiplier": 2}},  # param of another type
    {"type": "demand_spike", "parameters": {"multiplier": 50}},  # out of range
    {"type": "route_disruption", "duration_ticks": 0},
    {"type": "route_disruption", "parameters": {"route_ids": ["route-nowhere"]}},  # not in the live world
    {"type": "shipment_delay", "parameters": {"fuel_types": ["KEROSENE"]}},
])
async def test_bad_events_are_422(client: TestClient, body: dict[str, Any]) -> None:
    login(client, "admin")
    assert_error(client.post("/api/chaos/event", json=body), 422, "VALIDATION_ERROR")
    assert calls(client) == []


async def test_bad_faults_are_422(client: TestClient) -> None:
    login(client, "admin")
    for body in ({"type": "latency", "duration_seconds": 0}, {"type": "unavailable", "duration_seconds": 99999},
                 {"type": "stale_data", "parameters": {"rate": 0.5}},
                 {"type": "error_rate", "parameters": {"rate": 2}}):
        assert_error(client.post("/api/chaos/fault", json=body), 422, "VALIDATION_ERROR")
    assert calls(client) == []
