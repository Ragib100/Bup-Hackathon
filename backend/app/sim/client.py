"""The ONLY place that talks to the simulator. Timeouts, retry with backoff + jitter, circuit breaker,
stale-data detection, typed errors, and parsing of both error shapes ({"detail":…} and {"error":…}).

Errors:
  SimUnavailable      timeout / connection error / 503 / circuit open  → retry later, degraded mode
  SimDomainError      4xx business rejection (e.g. 409 ROUTE_DISRUPTED) → never retried
  SimInvalidResponse  2xx that is not JSON or does not match our models → keep last snapshot, alert
"""

import asyncio
import random
import time
from typing import Any

import httpx
from pydantic import BaseModel, TypeAdapter, ValidationError

from app.obs.logging import log
from app.obs.metrics import record_sim_request
from app.sim.models import (
    Allocation,
    DemandRow,
    Depot,
    Instance,
    Metrics,
    Region,
    Route,
    SimEvent,
    Snapshot,
    Station,
    SupplyArrival,
)

DEMAND_HISTORY_LIMIT = 1200  # 12 rows/tick → last ~100 ticks


class SimError(Exception):
    pass


class SimUnavailable(SimError):
    """Timeout, connection error, 503 fault, or circuit open."""


class SimDomainError(SimError):
    """4xx business rejection, e.g. 409 ROUTE_DISRUPTED."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(f"{status} {code}: {message}")
        self.status, self.code, self.message = status, code, message


class SimInvalidResponse(SimError):
    """2xx response that is not JSON or does not match the expected shape."""


class CircuitBreaker:
    """closed → (N failures) → open → (reset_after_s) → half_open → one success closes / one failure reopens."""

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
        if self.opened_at is not None:
            log.info("sim_breaker_closed")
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


def _validate[T: BaseModel](model: type[T], data: Any, path: str) -> T:
    try:
        return model.model_validate(data)
    except ValidationError as e:
        raise SimInvalidResponse(f"{path}: {e.error_count()} validation errors, first: {e.errors()[0]['msg']}") from e


def _validate_list[T: BaseModel](model: type[T], data: Any, path: str) -> list[T]:
    try:
        return TypeAdapter(list[model]).validate_python(data)  # type: ignore[valid-type]
    except ValidationError as e:
        raise SimInvalidResponse(f"{path}: {e.error_count()} validation errors, first: {e.errors()[0]['msg']}") from e


class SimClient:
    def __init__(
        self, base_url: str, timeout_s: float = 3.0, retries: int = 3,
        transport: httpx.AsyncBaseTransport | None = None, backoff_s: float = 0.2, max_in_flight: int = 4,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.retries, self.backoff_s = retries, backoff_s
        self.breaker = CircuitBreaker()
        self.stale = False
        self.last_ok: float | None = None
        self._http = httpx.AsyncClient(base_url=self.base_url, timeout=timeout_s, transport=transport)
        # At most N requests in flight. The sim has a small DB pool (5+10) and keeps working on requests we
        # already gave up on, so unbounded parallel retries could pile up and hang a slow simulator.
        self._slots = asyncio.Semaphore(max_in_flight)

    async def close(self) -> None:
        await self._http.aclose()

    async def _request(self, method: str, path: str, **kw: Any) -> Any:
        """One logical call = up to `retries` retries on 503/timeout/connection errors only."""
        if not self.breaker.allow():
            record_sim_request(path, "circuit_open", 0.0)
            raise SimUnavailable("circuit open")
        err: SimError = SimUnavailable("no attempt")
        for attempt in range(self.retries + 1):
            try:
                async with self._slots:
                    started = time.perf_counter()
                    r = await self._http.request(method, path, **kw)
            except httpx.TransportError as e:  # includes timeouts
                record_sim_request(path, "timeout" if isinstance(e, httpx.TimeoutException) else "conn_error",
                                   time.perf_counter() - started)
                err = SimUnavailable(f"{type(e).__name__}: {e}")
            else:
                record_sim_request(path, str(r.status_code), time.perf_counter() - started)
                if r.status_code == 503:
                    err = SimUnavailable(" ".join(_parse_error(r)))
                elif r.status_code >= 400:
                    self.breaker.success()  # sim is alive; it just said no
                    raise SimDomainError(r.status_code, *_parse_error(r))
                else:  # any 2xx (201 new allocation, 200/201 idempotent replay)
                    self.breaker.success()
                    self.last_ok = time.time()
                    if method == "GET":
                        self.stale = r.headers.get("x-simulator-stale", "").lower() == "true"
                    try:
                        return r.json()
                    except ValueError as e:
                        raise SimInvalidResponse(f"{path}: non-JSON {r.status_code} response") from e
            if attempt < self.retries:
                await asyncio.sleep(self.backoff_s * 2**attempt + random.uniform(0, self.backoff_s / 2))
        self.breaker.failure()
        log.warning("sim_request_failed", method=method, path=path, error=str(err))
        raise err

    # --- reads: one method per /v1 endpoint ---------------------------------------------
    async def health(self) -> dict[str, Any]:
        """/v1/health bypasses faults: tells 'sim down' apart from 'sim faulted'. No retry/breaker."""
        r = await self._http.get("/v1/health")
        r.raise_for_status()
        data: dict[str, Any] = r.json()
        return data

    async def instance(self) -> Instance:
        return _validate(Instance, await self._request("GET", "/v1/instance"), "/v1/instance")

    async def regions(self) -> list[Region]:
        return _validate_list(Region, await self._request("GET", "/v1/regions"), "/v1/regions")

    async def depots(self) -> list[Depot]:
        return _validate_list(Depot, await self._request("GET", "/v1/depots"), "/v1/depots")

    async def depot(self, depot_id: str) -> Depot:
        path = f"/v1/depots/{depot_id}"
        return _validate(Depot, await self._request("GET", path), path)

    async def stations(self) -> list[Station]:
        return _validate_list(Station, await self._request("GET", "/v1/stations"), "/v1/stations")

    async def station(self, station_id: str) -> Station:
        path = f"/v1/stations/{station_id}"
        return _validate(Station, await self._request("GET", path), path)

    async def routes(self) -> list[Route]:
        return _validate_list(Route, await self._request("GET", "/v1/routes"), "/v1/routes")

    async def supply_arrivals(self) -> list[SupplyArrival]:
        path = "/v1/supply-arrivals"
        return _validate_list(SupplyArrival, await self._request("GET", path), path)

    async def events(self) -> list[SimEvent]:
        return _validate_list(SimEvent, await self._request("GET", "/v1/events"), "/v1/events")

    async def allocations(self) -> list[Allocation]:
        return _validate_list(Allocation, await self._request("GET", "/v1/allocations"), "/v1/allocations")

    async def metrics(self) -> Metrics:
        return _validate(Metrics, await self._request("GET", "/v1/metrics"), "/v1/metrics")

    async def demand_history(self, station_id: str | None = None, limit: int = 240) -> list[DemandRow]:
        params: dict[str, Any] = {"limit": max(1, min(limit, 2000))}
        if station_id:
            params["station_id"] = station_id
        path = "/v1/demand-history"
        return _validate_list(DemandRow, await self._request("GET", path, params=params), path)

    async def snapshot(self) -> Snapshot:
        """All state for one tick, fetched in parallel. Stale if ANY response carried the stale header."""
        paths = {
            "instance": "/v1/instance", "regions": "/v1/regions", "depots": "/v1/depots",
            "stations": "/v1/stations", "routes": "/v1/routes", "supply_arrivals": "/v1/supply-arrivals",
            "events": "/v1/events", "allocations": "/v1/allocations", "metrics": "/v1/metrics",
        }
        stale = False

        async def get(path: str, **kw: Any) -> Any:
            nonlocal stale
            data = await self._request("GET", path, **kw)
            stale |= self.stale
            return data

        results = await asyncio.gather(
            *(get(p) for p in paths.values()),
            get("/v1/demand-history", params={"limit": DEMAND_HISTORY_LIMIT}),
        )
        data: dict[str, Any] = dict(zip([*paths, "demand_history"], results, strict=True))
        data["stale"] = stale
        return _validate(Snapshot, data, "snapshot")

    # --- writes (the only domain writes allowed) ---------------------------------------
    async def create_allocation(self, body: dict[str, Any]) -> Allocation:
        # Retrying is safe: same idempotency_key + same body returns the existing allocation.
        data = await self._request("POST", "/v1/allocations", json=body)
        return _validate(Allocation, data, "/v1/allocations")

    async def cancel_allocation(self, allocation_id: int) -> Allocation:
        path = f"/v1/allocations/{allocation_id}/cancel"
        return _validate(Allocation, await self._request("POST", path), path)

    # --- admin (chaos panel + tests only, NEVER the decision path) -------------------------------
    async def admin(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        """/admin bypasses the sim's own faults, so it skips our breaker too: "clear faults" must work
        while the breaker is open. No retries (not idempotent), no effect on stale/breaker state."""
        if not path.startswith("/admin/"):
            raise ValueError(f"not an admin path: {path}")
        started = time.perf_counter()
        try:
            r = await self._http.request(method, path, json=body)
        except httpx.TransportError as e:
            record_sim_request(path, "conn_error", time.perf_counter() - started)
            raise SimUnavailable(f"{type(e).__name__}: {e}") from e
        record_sim_request(path, str(r.status_code), time.perf_counter() - started)
        if r.status_code >= 400:
            raise SimDomainError(r.status_code, *_parse_error(r))
        try:
            return r.json()
        except ValueError as e:
            raise SimInvalidResponse(f"{path}: non-JSON {r.status_code} response") from e

async def _main() -> None:
    """`uv run python -m app.sim.client [URL]`: print a one-screen summary of the live world."""
    import sys

    from app.config import settings

    client = SimClient(sys.argv[1] if len(sys.argv) > 1 else settings.sim_base_url)
    try:
        s = await client.snapshot()
    finally:
        await client.close()
    i = s.instance
    print(f"Simulator {client.base_url}: scenario={i.scenario_id} seed={i.seed} tick={i.tick} "
          f"time={i.sim_time} status={i.status} stale={s.stale}")
    for d in s.depots:
        print(f"  depot   {d.id:<22} {d.status:<11} inv={d.inventory}")
    for st in s.stations:
        print(f"  station {st.id:<22} {st.status:<11} inv={st.inventory} x{st.demand_multiplier}")
    for rt in s.routes:
        print(f"  route   {rt.id:<26} {rt.status:<10} transit={rt.transit_ticks} max={rt.max_shipment:.0f}")
    upcoming = [a for a in s.supply_arrivals if a.status != "ARRIVED"]
    m = s.metrics
    print(f"  supply arrivals pending={len(upcoming)}  events={len(s.events)}  allocations={len(s.allocations)}  "
          f"demand rows={len(s.demand_history)}")
    print(f"  metrics service_level={m.service_level:.4f} unmet={m.unmet_demand_liters:.0f} L "
          f"failures={m.allocation_failures}")


if __name__ == "__main__":
    asyncio.run(_main())
