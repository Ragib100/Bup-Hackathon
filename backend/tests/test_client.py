import json
from pathlib import Path

import httpx
import pytest

from app.sim.client import SimClient, SimDomainError, SimInvalidResponse, SimUnavailable

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "snapshot_t8.json").read_text())
PATHS = {
    "/v1/instance": "instance", "/v1/regions": "regions", "/v1/depots": "depots", "/v1/stations": "stations",
    "/v1/routes": "routes", "/v1/supply-arrivals": "supply_arrivals", "/v1/events": "events",
    "/v1/allocations": "allocations", "/v1/demand-history": "demand_history", "/v1/metrics": "metrics",
}
ALLOC_BODY = {"idempotency_key": "k1", "source_depot_id": "depot-gazipur", "destination_station_id": "station-mirpur",
              "route_id": "route-gazipur-mirpur", "fuel_type": "DIESEL", "quantity": 1000}
ALLOC = {**ALLOC_BODY, "id": 1, "created_tick": 5, "status": "PENDING"}


def make(handler: httpx.MockTransport, retries: int = 2) -> SimClient:
    return SimClient("http://sim", retries=retries, transport=handler, backoff_s=0)


def world(req: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json=FIXTURE[PATHS[req.url.path]])


async def test_snapshot_parses_real_world() -> None:
    snap = await make(httpx.MockTransport(world)).snapshot()
    assert snap.tick == 8 and len(snap.stations) == 4 and len(snap.routes) == 6 and not snap.stale


async def test_every_read_endpoint_parses() -> None:
    c = make(httpx.MockTransport(world))
    assert (await c.instance()).tick == 8
    assert len(await c.regions()) == 2 and len(await c.depots()) == 2 and len(await c.stations()) == 4
    assert len(await c.routes()) == 6 and len(await c.supply_arrivals()) > 0 and await c.events() == []
    assert await c.allocations() == [] and (await c.metrics()).service_level == 1.0
    assert len(await c.demand_history(limit=5000)) > 0


async def test_demand_history_limit_is_clamped() -> None:
    seen: dict[str, str] = {}

    def handle(req: httpx.Request) -> httpx.Response:
        seen.update(req.url.params)
        return httpx.Response(200, json=[])

    await make(httpx.MockTransport(handle)).demand_history(limit=99999)
    assert seen["limit"] == "2000"


async def test_retries_503_then_succeeds() -> None:
    calls = {"n": 0}

    def handle(req: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] < 3:
            return httpx.Response(503, json={"error": {"code": "FAULT_INJECTED", "message": "x"}})
        return httpx.Response(200, json={"tick": 5, "sim_time": "2026-01-01T01:15:00"})

    c = make(httpx.MockTransport(handle))
    assert (await c.instance()).tick == 5
    assert calls["n"] == 3 and c.breaker.state == "closed"


async def test_timeout_is_retried_then_unavailable() -> None:
    calls = {"n": 0}

    def handle(req: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        raise httpx.ReadTimeout("slow", request=req)

    with pytest.raises(SimUnavailable, match="ReadTimeout"):
        await make(httpx.MockTransport(handle), retries=3).instance()
    assert calls["n"] == 4  # 1 try + 3 retries


async def test_breaker_opens_then_half_open_recovers() -> None:
    healthy = {"ok": False}

    def handle(req: httpx.Request) -> httpx.Response:
        if healthy["ok"]:
            return httpx.Response(200, json={"tick": 1, "sim_time": "2026-01-01T00:15:00"})
        return httpx.Response(503, json={})

    c = make(httpx.MockTransport(handle))
    for _ in range(c.breaker.fail_threshold):
        with pytest.raises(SimUnavailable):
            await c.instance()
    assert c.breaker.state == "open"
    with pytest.raises(SimUnavailable, match="circuit open"):
        await c.instance()

    c.breaker.opened_at = (c.breaker.opened_at or 0) - c.breaker.reset_after_s  # pretend 15s passed
    assert c.breaker.state == "half_open"
    healthy["ok"] = True
    await c.instance()
    assert c.breaker.state == "closed"


async def test_half_open_failure_reopens_immediately() -> None:
    c = make(httpx.MockTransport(lambda req: httpx.Response(503, json={})))
    c.breaker.failures, c.breaker.opened_at = 5, 0.0  # long ago → half_open
    assert c.breaker.state == "half_open"
    with pytest.raises(SimUnavailable):
        await c.instance()
    assert c.breaker.state == "open"


async def test_domain_error_is_parsed_and_not_retried() -> None:
    calls = {"n": 0}

    def handle(req: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(409, json={"detail": {"code": "ROUTE_DISRUPTED", "message": "no"}})

    c = make(httpx.MockTransport(handle))
    with pytest.raises(SimDomainError) as e:
        await c.create_allocation(ALLOC_BODY)
    assert e.value.code == "ROUTE_DISRUPTED" and e.value.status == 409 and calls["n"] == 1
    assert c.breaker.state == "closed"


async def test_pydantic_422_is_domain_error() -> None:
    c = make(httpx.MockTransport(lambda req: httpx.Response(422, json={"detail": [{"msg": "bad"}]})))
    with pytest.raises(SimDomainError) as e:
        await c.create_allocation({})
    assert e.value.code == "VALIDATION_ERROR"


async def test_stream_fault_error_shape_uses_detail() -> None:
    c = make(httpx.MockTransport(lambda req: httpx.Response(404, json={"detail": {"code": "NOT_FOUND"}})))
    with pytest.raises(SimDomainError) as e:
        await c.station("nope")
    assert e.value.code == "NOT_FOUND"


async def test_stale_header_sets_flag_and_marks_snapshot() -> None:
    def handle(req: httpx.Request) -> httpx.Response:
        headers = {"X-Simulator-Stale": "true"} if req.url.path == "/v1/depots" else {}
        return httpx.Response(200, json=FIXTURE[PATHS[req.url.path]], headers=headers)

    snap = await make(httpx.MockTransport(handle)).snapshot()
    assert snap.stale  # one stale response is enough


async def test_invalid_payload_raises_invalid_response() -> None:
    c = make(httpx.MockTransport(lambda req: httpx.Response(200, json={"tick": "not-a-number"})))
    with pytest.raises(SimInvalidResponse, match="/v1/instance"):
        await c.instance()
    assert c.breaker.state == "closed"  # sim is alive; don't trip the breaker


async def test_non_json_2xx_raises_invalid_response() -> None:
    c = make(httpx.MockTransport(lambda req: httpx.Response(200, text="<html>proxy error</html>")))
    with pytest.raises(SimInvalidResponse, match="non-JSON"):
        await c.metrics()


async def test_idempotent_replay_accepts_200_and_201() -> None:
    for status in (200, 201):
        c = make(httpx.MockTransport(lambda req, s=status: httpx.Response(s, json=ALLOC)))
        assert (await c.create_allocation(ALLOC_BODY)).id == 1


async def test_post_retry_resends_same_idempotency_key() -> None:
    keys: list[str] = []

    def handle(req: httpx.Request) -> httpx.Response:
        keys.append(json.loads(req.content)["idempotency_key"])
        return httpx.Response(503, json={}) if len(keys) == 1 else httpx.Response(201, json=ALLOC)

    await make(httpx.MockTransport(handle)).create_allocation(ALLOC_BODY)
    assert keys == ["k1", "k1"]
