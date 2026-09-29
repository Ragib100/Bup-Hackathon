"""The ONLY place that talks to the simulator. Timeouts, retry with backoff, circuit breaker,
stale-data detection, and parsing of both error shapes ({"detail":…} and {"error":…})."""

import asyncio
import random
import time
from typing import Any

import httpx

from app.obs.logging import log
from app.sim.models import Allocation, DemandRow, Instance, Snapshot


class SimError(Exception):
    pass


class SimUnavailable(SimError):
    """Timeout, connection error, 503 fault, or circuit open."""


class SimDomainError(SimError):
    """4xx business rejection, e.g. 409 ROUTE_DISRUPTED."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(f"{status} {code}: {message}")
        self.status, self.code, self.message = status, code, message


class CircuitBreaker:
    def __init__(self, fail_threshold: int = 5, reset_after_s: float = 15.0) -> None:
        self.fail_threshold, self.reset_after_s = fail_threshold, reset_after_s
        self.failures = 0
        self.opened_at: float | None = None

    @property
    def state(self) -> str:
        if self.opened_at is None:
            return "closed"
        return "half_open" if time.monotonic() - self.opened_at >= self.reset_after_s else "open"

    def allow(self) -> bool:
        return self.state != "open"

    def success(self) -> None:
        self.failures, self.opened_at = 0, None

    def failure(self) -> None:
        self.failures += 1
        if self.state == "half_open" or self.failures >= self.fail_threshold:
            if self.opened_at is None:
                log.warning("sim_breaker_open", failures=self.failures)
            self.opened_at = time.monotonic()


def _parse_error(r: httpx.Response) -> tuple[str, str]:
    try:
        body = r.json()
    except ValueError:
        return f"HTTP_{r.status_code}", r.text[:200]
    err = body.get("detail", body.get("error")) if isinstance(body, dict) else None
    if isinstance(err, dict):
        return str(err.get("code", f"HTTP_{r.status_code}")), str(err.get("message", ""))
    if isinstance(err, list):
        return "VALIDATION_ERROR", str(err)[:200]
    return f"HTTP_{r.status_code}", str(err or "")[:200]


class SimClient:
    def __init__(
        self, base_url: str, timeout_s: float = 3.0, retries: int = 2,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.retries = retries
        self.breaker = CircuitBreaker()
        self.stale = False
        self.last_ok: float | None = None
        self._http = httpx.AsyncClient(base_url=self.base_url, timeout=timeout_s, transport=transport)

    async def close(self) -> None:
        await self._http.aclose()

    async def _request(self, method: str, path: str, **kw: Any) -> Any:
        if not self.breaker.allow():
            raise SimUnavailable("circuit open")
        err: SimError = SimUnavailable("no attempt")
        for attempt in range(self.retries + 1):
            try:
                r = await self._http.request(method, path, **kw)
            except httpx.TransportError as e:
                err = SimUnavailable(f"{type(e).__name__}: {e}")
            else:
                if r.status_code == 503:
                    err = SimUnavailable(" ".join(_parse_error(r)))
                elif r.status_code >= 400:
                    self.breaker.success()  # sim is alive; it just said no
                    raise SimDomainError(r.status_code, *_parse_error(r))
                else:
                    self.breaker.success()
                    self.last_ok = time.time()
                    if method == "GET":
                        self.stale = r.headers.get("x-simulator-stale", "").lower() == "true"
                    return r.json()
            if attempt < self.retries:
                await asyncio.sleep(0.2 * 2**attempt + random.uniform(0, 0.1))
        self.breaker.failure()
        log.warning("sim_request_failed", method=method, path=path, error=str(err))
        raise err

    # --- reads -------------------------------------------------------------------------
    async def health(self) -> dict[str, Any]:
        """/v1/health bypasses faults: tells 'sim down' apart from 'sim faulted'."""
        r = await self._http.get("/v1/health")
        r.raise_for_status()
        data: dict[str, Any] = r.json()
        return data

    async def instance(self) -> Instance:
        return Instance.model_validate(await self._request("GET", "/v1/instance"))

    async def demand_history(self, station_id: str | None = None, limit: int = 240) -> list[DemandRow]:
        params: dict[str, Any] = {"limit": limit}
        if station_id:
            params["station_id"] = station_id
        rows = await self._request("GET", "/v1/demand-history", params=params)
        return [DemandRow.model_validate(x) for x in rows]

    async def snapshot(self) -> Snapshot:
        paths = {
            "instance": "/v1/instance", "regions": "/v1/regions", "depots": "/v1/depots",
            "stations": "/v1/stations", "routes": "/v1/routes", "supply_arrivals": "/v1/supply-arrivals",
            "events": "/v1/events", "allocations": "/v1/allocations", "metrics": "/v1/metrics",
        }
        results = await asyncio.gather(*(self._request("GET", p) for p in paths.values()))
        stale = self.stale
        data = dict(zip(paths, results, strict=True))
        data["demand_history"] = await self._request("GET", "/v1/demand-history", params={"limit": 240})
        data["stale"] = stale or self.stale
        return Snapshot.model_validate(data)

    # --- writes (the only domain writes allowed) ---------------------------------------
    async def create_allocation(self, body: dict[str, Any]) -> Allocation:
        # Retrying is safe: same idempotency_key + same body returns the existing allocation.
        return Allocation.model_validate(await self._request("POST", "/v1/allocations", json=body))

    async def cancel_allocation(self, allocation_id: int) -> Allocation:
        data = await self._request("POST", f"/v1/allocations/{allocation_id}/cancel")
        return Allocation.model_validate(data)
