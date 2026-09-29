# Ragib · Backend core & simulator integration
Owns: `backend/app/{main.py,config.py,pipeline.py,sim/,state/,db/,decisions/,api/routes_*.py}` (not `routes_auth.py`)
Start a task: open Claude in the repo folder and type **`I am Ragib. Do RG-01.`**
Total: 7 tasks · 10 sessions. `[ ]` = todo, `[~]` = in progress, `[x]` = merged to main.

---
### RG-01 · Backend skeleton `[ ]`
Sessions 1 · Wave 1 · Depends: none · Unblocks: RG-02, RG-03, SA-02
- **Starting point:** skeleton already exists (main.py, config.py, obs/logging.py, Dockerfile, pyproject with ALL deps). Run `uv lock && uv sync`, make `uv run pytest` + ruff pass, fix anything broken.
- uv project in `backend/` (py3.12): fastapi, uvicorn, pydantic-settings, structlog, httpx; dev: pytest, pytest-asyncio, respx, ruff, mypy.
- `app/main.py` app factory + lifespan, `app/config.py` (all env from `.env.example`), `app/obs/logging.py` JSON structlog, `GET /api/health` (simple ok for now).
- `backend/Dockerfile`: multi-stage, non-root user, `HEALTHCHECK`, port 8080.
- ruff + mypy + pytest config in `pyproject.toml`, and one smoke test.
- Done when: `uv run pytest -q` passes, `uv run uvicorn app.main:app --port 8080` serves `/api/health`.

### RG-02 · Simulator models + resilient client `[ ]`
Sessions 2 · Wave 1 · Depends: RG-01 · Unblocks: RG-04, RS-02
- **Starting point:** MVP in `sim/models.py`, `sim/client.py`, `sim/check.py`, tests in `tests/test_client.py`. Review, harden, extend tests.
- `app/sim/models.py`: Pydantic models for every sim payload + `Fuel` StrEnum + `Snapshot` (see CONTRACTS §3).
- `app/sim/client.py`: one method per /v1 endpoint; timeout 3s; tenacity retry (3×, exp backoff + jitter) on 503/timeout only; circuit breaker (open after 5 fails, half-open after 15s); parses both error shapes; sets `stale` from `X-Simulator-Stale`; raises typed errors (`SimUnavailable`, `SimDomainError(code)`).
- `build_snapshot()` gathers everything in parallel (asyncio.gather). demand-history uses `limit=1200` (~100 ticks).
- Tests with respx: success, 503 retry, breaker opens, stale header, 409 parsing.
- Done when: tests pass, and against the running sim `uv run python -m app.sim.client` prints a snapshot summary.

### RG-03 · Database + snapshot store `[ ]`
Sessions 1 · Wave 2 · Depends: RG-01 · Unblocks: RG-04, SA-03
- SQLAlchemy 2 async + asyncpg + Alembic. Tables: `snapshots(tick, data jsonb, stale)`, `alerts`, `recommendations`, `decisions`, `audit_log`, `users` (empty; Saif fills logic).
- `app/state/repo.py`: save/load latest snapshot. In-memory last-known-good that survives DB down.
- Done when: `uv run alembic upgrade head` works on compose Postgres, and repo tests pass.

### RG-04 · Tick loop (SSE + polling fallback + pipeline) `[ ]`
Sessions 2 · Wave 2 · Depends: RG-02, RG-03 · Unblocks: RG-05, SA-04
- **Starting point:** MVP in `sim/stream.py` + `pipeline.py`. Review and test against the running sim.
- `app/sim/stream.py`: SSE listener; reconnect with backoff; if no event for 45s or 503, fall back to polling `/v1/instance` every 2s; full re-GET after reconnect.
- `app/pipeline.py`: on new tick run snapshot → forecast → risk → detect → plan → explain → save → publish (CONTRACTS §3). Each intel step is wrapped: on exception, log `event="fallback"` and use a stub/fallback so the loop never dies. Use stubs until Rashed's modules land.
- In-process pub/sub for UI SSE.
- Done when: with the sim running (`curl -X POST localhost:8000/admin/run`), logs show one pipeline run per tick, and killing the sim does not crash the backend.

### RG-05 · Read API + UI stream `[ ]`
Sessions 1 · Wave 2 · Depends: RG-04 · Unblocks: AR-06, SA-07
- **Starting point:** MVP in `api/routes.py` + `schemas.py`. Add contract tests in `tests/test_api.py`.
- Implement every GET in CONTRACTS §1 (except auth/chaos) + `GET /api/stream` SSE. Response shapes exactly as CONTRACTS §2.
- `/api/health` becomes the real one (component checks, p95, error rate, breaker, stale).
- Done when: `curl localhost:8080/api/state` returns a contract-shaped JSON, and `/docs` lists all routes.

### RG-06 · Decision flow `[ ]`
Sessions 2 · Wave 3 · Depends: RG-05, RS-04, SA-03 · Unblocks: RG-07, AR-05
- **Starting point:** MVP in `decisions/service.py` (approve/reject/cancel/track). Missing: 409 mapping, persistence, audit log.
- approve → build idempotency key (`app/decisions/keys.py`, persisted BEFORE the POST) → `POST /v1/allocations` → save Decision → track lifecycle via SSE/REST → audit_log row for every step.
- 409 mapping: ROUTE_CAPACITY → split; ROUTE_DISRUPTED → next alternative; DISPATCH_CAPACITY → retry next tick; INSUFFICIENT_INVENTORY/DESTINATION_CAPACITY → re-fetch + mark failed with reason.
- reject and cancel endpoints. Recommendations expire after 4 ticks.
- Done when: approving a recommendation creates a sim allocation that reaches ARRIVED (verify at `localhost:8000/admin`), and a double-click does not create two allocations.

### RG-07 · Auto mode + integration tests `[ ]`
Sessions 1 · Wave 4 · Depends: RG-06
- `PUT /api/settings/mode`. Auto submits only if confidence ≥ `AUTO_CONFIDENCE_MIN` AND not stale AND breaker closed. Otherwise it stays pending for a human.
- `tests/integration/` (`@pytest.mark.sim`): `/admin/reset` → pause → act → `/admin/step` N → assert. Cover: normal refill, demand_spike, route_disruption reroute, error_rate fault → degraded then recovery.
- Done when: `uv run pytest -m sim` passes against the compose sim.

---
## Log (newest last: date · task · what changed · notes for next task)
