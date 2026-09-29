"""API contract tests: every response shape matches docs/CONTRACTS.md §2 and every error uses the
{"error": {"code", "message"}} shape. Runs the real app with a fake simulator (no network)."""

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api.security import limiter
from app.api.users import Users
from app.decisions.service import DecisionService
from app.main import create_app
from app.obs.requests import RequestStats
from app.pipeline import Engine
from app.sim.models import DemandRow, Snapshot
from app.state.store import Store

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "snapshot_t8.json").read_text())

# Field sets straight from docs/CONTRACTS.md §2
STATE = {"tick", "sim_time", "sim_status", "stale", "degraded", "updated_at", "depots", "stations", "routes",
         "supply_arrivals", "events", "metrics", "in_transit"}
HEALTH = {"status", "components", "p95_ms", "error_rate", "sim_tick", "stale", "breaker"}
COMPONENTS = {"backend", "database", "simulator", "forecast", "decision_engine"}
ALERT = {"id", "tick", "created_at", "resolved_at", "type", "severity", "message"}
RECOMMENDATION = {"id", "tick", "updated_tick", "created_at", "status", "station_id", "depot_id", "route_id",
                  "fuel", "quantity", "reason", "signals", "constraints", "impact", "confidence", "alternatives",
                  "engine", "explanation", "explanation_source"}
IMPACT = {"risk_before", "risk_after", "hours_before", "hours_after"}
DECISION = {"id", "recommendation_id", "created_at", "actor", "mode", "action", "allocation_id",
            "idempotency_key", "allocation_status", "error_code"}
FORECAST = {"station_id", "fuel", "history", "forecast", "projection", "model"}
INCIDENT = {"tick", "alert_ids", "text", "source", "generated_at"}


class FakeSim:
    def __init__(self, snap: Snapshot) -> None:
        self.snap, self.stale = snap, False

        class _B:
            state = "closed"

        self.breaker = _B()

    async def snapshot(self) -> Snapshot:
        return self.snap

    async def health(self) -> dict[str, Any]:
        return {"status": "ok"}

    async def demand_history(self, station_id: str | None = None, limit: int = 240) -> list[DemandRow]:
        return [r for r in self.snap.demand_history if station_id in (None, r.station_id)]


class FakeListener:
    connected = True


async def _running_app(starve: bool = True) -> TestClient:
    snap = Snapshot.model_validate(FIXTURE)
    if starve:  # low stock → alerts + recommendations exist
        for st in snap.stations:
            for f in st.inventory:
                st.inventory[f] = st.capacity[f] * 0.05
    store, sim = Store(), FakeSim(snap)
    engine = Engine(store, sim, DecisionService(store, sim))  # type: ignore[arg-type]
    await engine.run_once()
    app = create_app()  # lifespan is NOT started (no real sim/db); wire state by hand
    app.state.store, app.state.client, app.state.engine = store, sim, engine
    app.state.decisions, app.state.listener, app.state.repo = engine.decisions, FakeListener(), None
    app.state.stats = RequestStats()
    users = Users(None)  # in-memory accounts, one per role
    for role in ("viewer", "operator", "admin"):
        await users.upsert(role, f"{role}-password-123", role)
    app.state.users = users
    limiter._hits.clear()
    return TestClient(app, raise_server_exceptions=False)


def login(client: TestClient, role: str) -> TestClient:
    r = client.post("/api/auth/login", json={"username": role, "password": f"{role}-password-123"})
    assert r.status_code == 200, r.text
    return client


@pytest.fixture
async def client() -> TestClient:
    return await _running_app()


def assert_error(r: Any, status: int, code: str) -> None:
    assert r.status_code == status, r.text
    body = r.json()
    assert set(body) == {"error"} and body["error"]["code"] == code and "message" in body["error"]


async def test_state_shape(client: TestClient) -> None:
    body = client.get("/api/state").json()
    assert set(body) == STATE
    st = body["stations"][0]
    assert {"id", "status", "capacity", "inventory", "risk"} <= set(st)
    assert set(st["risk"]) == set(st["capacity"])
    assert set(st["risk"]["DIESEL"]) == {"hours_to_stockout", "p_stockout", "level"}
    assert st["risk"]["DIESEL"]["level"] in {"ok", "watch", "critical"}


async def test_health_shape(client: TestClient) -> None:
    body = client.get("/api/health").json()
    assert set(body) == HEALTH and set(body["components"]) == COMPONENTS
    assert body["status"] in {"ok", "degraded", "down"} and body["breaker"] in {"closed", "open", "half_open"}
    assert all(c["status"] in {"ok", "degraded", "down"} for c in body["components"].values())


async def test_alerts_recommendations_decisions_shapes(client: TestClient) -> None:
    alerts = client.get("/api/alerts?active=true").json()
    assert alerts and all(set(a) >= ALERT for a in alerts)
    recs = client.get("/api/recommendations?status=pending").json()
    assert recs and all(set(r) == RECOMMENDATION and set(r["impact"]) == IMPACT for r in recs)
    assert all(0 <= r["confidence"] <= 1 and r["engine"] in {"lp", "greedy"} for r in recs)
    assert client.get("/api/decisions?limit=5").json() == []


async def test_station_forecast_shape(client: TestClient) -> None:
    body = client.get("/api/stations/station-mirpur/forecast?fuel=DIESEL").json()
    assert set(body) >= FORECAST
    assert body["forecast"] and set(body["forecast"][0]) == {"tick", "mean", "lo", "hi"}
    assert body["projection"] and set(body["projection"][0]) == {"tick", "inventory"}
    assert set(body["model"]) == {"source", "version", "mae"}


async def test_incident_summary(client: TestClient) -> None:
    body = client.get("/api/incidents/summary").json()
    assert set(body) == INCIDENT and body["source"] in {"llm", "template"} and body["alert_ids"]


async def test_mode_roundtrip(client: TestClient) -> None:
    login(client, "admin")
    assert client.put("/api/settings/mode", json={"mode": "auto"}).json() == {"mode": "auto"}
    assert client.get("/api/settings/mode").json() == {"mode": "auto"}


# --- errors: always {"error": {...}}, never FastAPI's {"detail": ...} -------------------------
async def test_bad_body_is_validation_error(client: TestClient) -> None:
    login(client, "admin")
    assert_error(client.put("/api/settings/mode", json={"mode": "chaos"}), 422, "VALIDATION_ERROR")
    assert_error(client.put("/api/settings/mode", content=b"not json",
                            headers={"content-type": "application/json"}), 422, "VALIDATION_ERROR")
    assert_error(client.get("/api/decisions?limit=99999"), 422, "VALIDATION_ERROR")


async def test_unknown_things_are_404(client: TestClient) -> None:
    assert_error(client.get("/api/nope"), 404, "HTTP_404")
    assert_error(client.get("/api/stations/nope/forecast?fuel=DIESEL"), 404, "NOT_FOUND")
    login(client, "operator")
    assert_error(client.post("/api/recommendations/999999/approve"), 404, "NOT_FOUND")


async def test_no_snapshot_is_no_data() -> None:
    app = create_app()
    store = Store()
    app.state.store = store
    assert_error(TestClient(app).get("/api/state"), 503, "NO_DATA")


async def test_every_contract_route_is_in_openapi(client: TestClient) -> None:
    paths = set(client.get("/openapi.json").json()["paths"])
    expected = {"/api/health", "/api/state", "/api/stations/{station_id}/forecast", "/api/alerts",
                "/api/incidents/summary", "/api/recommendations", "/api/recommendations/{rec_id}/approve",
                "/api/recommendations/{rec_id}/reject", "/api/decisions", "/api/allocations/{allocation_id}/cancel",
                "/api/settings/mode", "/api/stream"}
    assert expected <= paths


async def test_health_probe_is_shared_under_load() -> None:
    """SA-07: 20 concurrent /api/health → one sim /v1/health call (no per-request probe pile-up)."""
    import asyncio

    from app.api import routes

    class FakeClient:
        calls = 0

        async def health(self) -> dict[str, Any]:
            FakeClient.calls += 1
            await asyncio.sleep(0.05)
            return {"status": "ok"}

    routes._sim_probe.update(at=0.0, error=None)
    await asyncio.gather(*(routes._probe_sim(FakeClient()) for _ in range(20)))
    assert FakeClient.calls == 1
    routes._sim_probe.update(at=0.0, error=None)
