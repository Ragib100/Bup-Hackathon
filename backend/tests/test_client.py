import httpx
import pytest

from app.sim.client import SimClient, SimDomainError, SimUnavailable


def make(handler: httpx.MockTransport) -> SimClient:
    return SimClient("http://sim", retries=2, transport=handler)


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


async def test_breaker_opens_after_repeated_failures() -> None:
    c = make(httpx.MockTransport(lambda req: httpx.Response(503, json={})))
    for _ in range(c.breaker.fail_threshold):
        with pytest.raises(SimUnavailable):
            await c.instance()
    assert c.breaker.state == "open"
    with pytest.raises(SimUnavailable, match="circuit open"):
        await c.instance()


async def test_domain_error_is_parsed_and_not_retried() -> None:
    calls = {"n": 0}

    def handle(req: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(409, json={"detail": {"code": "ROUTE_DISRUPTED", "message": "no"}})

    c = make(httpx.MockTransport(handle))
    with pytest.raises(SimDomainError) as e:
        await c.create_allocation({})
    assert e.value.code == "ROUTE_DISRUPTED" and calls["n"] == 1


async def test_stale_header_sets_flag() -> None:
    c = make(httpx.MockTransport(lambda req: httpx.Response(
        200, json={"tick": 1, "sim_time": "2026-01-01T00:15:00+00:00"}, headers={"X-Simulator-Stale": "true"})))
    await c.instance()
    assert c.stale
