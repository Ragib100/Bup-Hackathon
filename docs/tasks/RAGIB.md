# Ragib · Backend core & simulator integration
Owns: `backend/app/{main.py,config.py,pipeline.py,schemas.py,sim/,state/,db/,decisions/,api/routes.py}`, `backend/{Dockerfile,alembic/,alembic.ini,uv.lock}`, `backend/tests/{conftest.py,test_client.py,test_api.py,test_integration_sim.py,integration/}` (not `routes_auth.py`/`deps.py`: Saif)
Start a task: open Claude in the repo folder and type **`I am Ragib. Do RG-01.`**
Total: 7 tasks · 10 sessions. `[ ]` = todo, `[~]` = in progress, `[x]` = merged to main.

---
### RG-01 · Backend skeleton `[x]`
Sessions 1 · Wave 1 · Depends: none · Unblocks: RG-02, RG-03, SA-02
- **Starting point:** skeleton already exists (main.py, config.py, obs/logging.py, Dockerfile, pyproject with ALL deps). Run `uv lock && uv sync`, make `uv run pytest` + ruff pass, fix anything broken.
- uv project in `backend/` (py3.12): fastapi, uvicorn, pydantic-settings, structlog, httpx; dev: pytest, pytest-asyncio, ruff, mypy (tests mock HTTP with `httpx.MockTransport`, no respx). Commit `uv.lock`: only this task creates it.
- `app/main.py` app factory + lifespan, `app/config.py` (all env from `.env.example`), `app/obs/logging.py` JSON structlog, `GET /api/health` (simple ok for now).
- `backend/Dockerfile`: multi-stage, non-root user, `HEALTHCHECK`, port 8080.
- ruff + mypy + pytest config in `pyproject.toml`, and one smoke test.
- Done when: `uv run pytest -q` passes, `uv run uvicorn app.main:app --port 8080` serves `/api/health`.

### RG-02 · Simulator models + resilient client `[x]`
Sessions 2 · Wave 1 · Depends: RG-01 · Unblocks: RG-04, RS-02
- **Starting point:** MVP in `sim/models.py`, `sim/client.py`, `sim/check.py`, tests in `tests/test_client.py`. Review, harden, extend tests.
- `app/sim/models.py`: Pydantic models for every sim payload + `Fuel` StrEnum + `Snapshot` (see CONTRACTS §3).
- `app/sim/client.py`: one method per /v1 endpoint; timeout 3s; retry (3×, exp backoff + jitter) on 503/timeout only; circuit breaker (open after 5 fails, half-open after 15s); parses both error shapes; sets `stale` from `X-Simulator-Stale`; raises typed errors (`SimUnavailable`, `SimDomainError(code)`).
- `build_snapshot()` gathers everything in parallel (asyncio.gather). demand-history uses `limit=1200` (~100 ticks).
- **Invalid responses:** a Pydantic `ValidationError` or non-JSON 2xx must be raised as `SimInvalidResponse(SimError)`, so the pipeline keeps the last snapshot and raises a `sim_invalid_response` alert (today it escapes to `pipeline_crash`). `create_allocation` accepts any 2xx (the guide says both 200 and 201 for an idempotent replay).
- Tests with `httpx.MockTransport`: success, 503 retry, breaker opens, stale header, 409 parsing, invalid payload → `SimInvalidResponse`, replay returning 200.
- Done when: tests pass, and against the running sim `uv run python -m app.sim.client` prints a snapshot summary.

### RG-03 · Database + snapshot store `[x]`
Sessions 1 · Wave 2 · Depends: RG-01, SA-01 (Postgres in compose) · Unblocks: RG-04, SA-03
- SQLAlchemy 2 async + asyncpg + Alembic. Tables: `snapshots(tick, data jsonb, stale)`, `alerts`, `recommendations`, `decisions`, `audit_log`, `users` (empty; Saif fills logic).
- `app/state/repo.py`: save/load latest snapshot. In-memory last-known-good that survives DB down.
- Done when: `uv run alembic upgrade head` works on compose Postgres, and repo tests pass.

### RG-04 · Tick loop (SSE + polling fallback + pipeline) `[x]`
Sessions 2 · Wave 2 · Depends: RG-02, RG-03 · Unblocks: RG-05, SA-04
- **Starting point:** MVP in `sim/stream.py` + `pipeline.py`. Review and test against the running sim.
- `app/sim/stream.py`: SSE listener; reconnect with backoff; if no event for 45s or 503, fall back to polling `/v1/instance` every 2s; full re-GET after reconnect.
- `app/pipeline.py`: on new tick run snapshot → forecast → risk → detect → plan → explain → save → publish (CONTRACTS §3). Each intel step is wrapped: on exception, log `event="fallback"` and use a stub/fallback so the loop never dies. Use stubs until Rashed's modules land.
- In-process pub/sub for UI SSE.
- Done when: with the sim running (`curl -X POST localhost:8000/admin/run`), logs show one pipeline run per tick, and killing the sim does not crash the backend.

### RG-05 · Read API + UI stream `[x]`
Sessions 1 · Wave 2 · Depends: RG-04 · Unblocks: AR-06, SA-07
- **Starting point:** MVP in `api/routes.py` + `schemas.py`. Add contract tests in `tests/test_api.py`.
- Implement every GET in CONTRACTS §1 (except auth/chaos) + `GET /api/stream` SSE. Response shapes exactly as CONTRACTS §2.
- `/api/health` becomes the real one (component checks, p95, error rate, breaker, stale).
- Exception handlers in `main.py` so **every** error uses the CONTRACTS §1 shape (`RequestValidationError` → 422 `VALIDATION_ERROR`, `HTTPException` → `HTTP_<status>`). Test that a bad body never returns `{"detail":…}`.
- `GET /api/incidents/summary` → `IncidentSummary`: calls Saif's `summarize_incident()` in a background task when the set of active alert ids changes; the endpoint only returns the cached result (template until the LLM answers).
- Done when: `curl localhost:8080/api/state` returns a contract-shaped JSON, and `/docs` lists all routes.

### RG-06 · Decision flow `[x]`
Sessions 2 · Wave 3 · Depends: RG-05, RS-04, SA-03 · Unblocks: RG-07 (AR-05 switches from mocks to live data here)
- **Starting point:** MVP in `decisions/service.py` (approve/reject/cancel/track). Missing: re-check, frozen retry, 409 mapping, persistence, audit log. Design: ARCHITECTURE.md control loop steps 6–8.
- Add `updated_tick` to `Recommendation` (set on every in-place refresh in `pipeline._merge_recommendations`). Approve takes optional `{updated_tick}`; mismatch → 409 `REC_CHANGED`.
- approve → **re-check against the latest snapshot** (route AVAILABLE, station OPEN, depot stock + dispatch left, station headroom incl. in-transit; fail → `failed` + reason, no POST) → key `fuelops-r{id}-t{updated_tick}` (`app/decisions/keys.py`, persisted BEFORE the POST) → `POST /v1/allocations` → save Decision → track lifecycle via SSE/REST → audit_log row for every step.
- On `SimUnavailable` the rec stays `approved` and **frozen** (the pipeline must not refresh it), and each tick re-submits the same key + body until 2xx → `submitted` or 4xx → `failed`. Today the code resets it to `pending`, so the next refresh changes the body → 409 IDEMPOTENCY_KEY_MISMATCH or a duplicate allocation.
- 409 mapping: ROUTE_CAPACITY → split; ROUTE_DISRUPTED → next alternative; DISPATCH_CAPACITY → retry next tick; INSUFFICIENT_INVENTORY/DESTINATION_CAPACITY → re-fetch + mark failed with reason.
- reject and cancel endpoints. Expiry: a pending rec expires as soon as the planner stops proposing it (already in `_merge_recommendations`); no fixed tick count.
- Tests: double approve → one allocation; approve with old `updated_tick` → 409; 503 then success → same key both times.
- Done when: approving a recommendation creates a sim allocation that reaches ARRIVED (verify at `localhost:8000/admin`), and a double-click does not create two allocations.

### RG-07 · Auto mode + integration tests `[~]`
Sessions 1 · Wave 4 · Depends: RG-06
- `PUT /api/settings/mode`. Auto submits only if confidence ≥ `AUTO_CONFIDENCE_MIN` AND not stale AND breaker closed. Otherwise it stays pending for a human.
- `tests/integration/` (`@pytest.mark.sim`): `/admin/reset` → pause → act → `/admin/step` N → assert. Cover: normal refill, demand_spike, route_disruption reroute, error_rate fault → degraded then recovery.
- Done when: `uv run pytest -m sim` passes against the compose sim.

---
## Log (newest last: date · task · what changed · notes for next task)
2026-09-29 · RG-01 · uv.lock + .python-version (3.12) added; ruff line-length 120; fixed mypy ignores, /api/health typing, reroute test. 12 tests + ruff + mypy green. Live check vs sim: health ok, 5 recs/8 alerts at tick 60, approve → allocation ARRIVED, double approve → 409 NOT_PENDING, check-sim COMPATIBLE · Next: RG-02 hardening; first `uv sync` downloads ~70 pkgs (slow on weak Wi-Fi).
2026-09-29 · RG-02 · client: one typed method per /v1 endpoint, SimInvalidResponse (bad JSON/shape, breaker untouched), any 2xx on POST, demand-history 1200 + clamp, snapshot stale if any response stale, half-open recovery; pipeline keeps last snapshot + `sim_invalid_response` alert; Fuel StrEnum; `python -m app.sim.client` summary. 25 tests green. Live faults verified: stale_data → stale=True, unavailable → breaker opens after 5. Compose service renamed `simulator-api` (matches organizers' compose) · Next: RG-03 needs SA-01 Postgres; RG-04/05 can start.
2026-09-29 · RG-03 · db/models.py (snapshots, alerts, recommendations, decisions, audit_log, users; jsonb `data`), Alembic (async env, initial migration), state/repo.py: flush only changed rows (digest), snapshot per tick without demand_history, prune to 5000, restore (ids continue, last-known-good, history), DB-down tolerant. Container runs `alembic upgrade head` on start · Gotcha: Snapshot.demand_history now defaults to [].
2026-09-29 · RG-04 · pipeline: SSE wakes per tick; stream down → poll /v1/instance every 2s, full run only on tick change; 10s refresh while live; per-step fallbacks (forecast/risk/planner/explain); system alerts (sys:*) separated so an outage no longer resolves stockout alerts (bug fixed); audit for degraded on/off, reset, approve/reject/cancel; one `pipeline_run` log per tick. Live: 26 ticks → 26 runs; sim killed → degraded + breaker open + state still served; sim back → recovered; no tracebacks. 30 tests green · Next: RG-05.
2026-09-29 · RG-05 · every CONTRACTS §1 GET + /api/stream; Recommendation.updated_tick; GET /api/incidents/summary (cached, regenerated in a background thread only when active alert ids change; template summarize_incident in explain.py until SA-05); main.py handlers: 422 VALIDATION_ERROR, HTTP_<status> (or dict detail code), 500 INTERNAL_ERROR without stack traces; tests/test_api.py: 10 contract tests (shapes, errors never `detail`, NO_DATA, openapi routes). 40 tests green; verified in docker via :3000 · Next: RG-06 (approve `updated_tick` → REC_CHANGED, 409 mapping).
2026-09-29 · RG-06 · (done by Saif) decisions/service.py: approve pins updated_tick (409 REC_CHANGED), re-check vs latest snapshot (route/station/depot status, depot stock + dispatch left, station headroom incl. in-transit; quantity clamped, <500 L → failed PRECHECK_FAILED, no POST), key saved to DB before POST, ROUTE_DISRUPTED/DEPOT_CLOSED → next alternative (new key -a1), ROUTE_CAPACITY → re-read route + send what fits, DISPATCH_CAPACITY/sim down → rec frozen `approved`, `retry_frozen()` each tick with same key+body (finds the allocation if only the answer was lost), other 409 → failed; audit row per step + lifecycle changes; planner skips (station,fuel) with a frozen rec; sim reset expires frozen recs; repo.flush locked. updated_tick now bumps only on a real shipment change (at ~1 tick/s every approve was REC_CHANGED). sim client: max 4 requests in flight (sim hung from a retry pile-up). 10 tests. Live: double click → 1 allocation ARRIVED + 409 NOT_PENDING · Next: RG-07 auto mode + sim integration tests.
2026-09-29 · RG-07 · auto gate in pipeline (auto_block_reason: stale / breaker not closed / degraded; conf ≥ AUTO_CONFIDENCE_MIN; approve pins updated_tick; auto_paused/auto_resumed logged+audited once per change; shown in /api/health decision_engine detail) + tests/test_auto_mode.py (8 unit) + tests/integration/ (world.py harness, 5 @sim scenarios: refill→ARRIVED + no double allocation, demand_spike forecast→alert, route_disruption reroute→ARRIVED, error_rate 1.0 → degraded/breaker/auto paused → recovery, auto end-to-end + stale pause); removed tests/test_integration_sim.py stub · NOT YET RUN against a sim (no Docker here): stays [~] until `uv run pytest -m sim` passes on a PC with `make sim-up`
