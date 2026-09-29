# Saif · DevOps, security, observability, GenAI, load test
Owns: `infra/**`, `.github/**`, `loadtest/**`, `Makefile`, `backend/app/{obs/,chaos/,intel/explain.py,api/routes_auth.py,api/deps.py}`
Start a task: open Claude in the repo folder and type **`I am Saif. Do SA-01.`**
Total: 7 tasks · 10 sessions. `[ ]` = todo, `[~]` = in progress, `[x]` = merged to main.

---
### SA-01 · Infra base + Makefile `[x]`
Sessions 1 · Wave 1 · Depends: none · Unblocks: SA-02, RG-03 (needs Postgres), everyone's local sim
- **Starting point:** `infra/docker-compose.yml` (sim, backend, frontend), `Makefile`, and Prometheus/Grafana config files exist. Add postgres, prometheus, and grafana services here in SA-01 (fix the compose comment that says SA-02 adds Postgres); verify `make up`.
- `infra/docker-compose.yml`: simulator (pinned 1.0.0), postgres:17 (volume, healthcheck, internal only), prometheus, grafana (pinned tags, `env_file: ../.env`). Networks: `internal` + `public`.
- `Makefile` at the root with simple commands: `make up`, `make down`, `make logs`, `make sim-run`, `make sim-pause`, `make sim-reset`, `make test`, `make lint`.
- Done when: `make up`, then `curl localhost:8000/v1/health` returns ok, and Grafana opens on :3001.

### SA-02 · App services in compose + CI/CD `[x]`
Sessions 2 · Wave 2 · Depends: SA-01, RG-01, AR-01
- **Starting point:** basic `.github/workflows/ci.yml` exists; add the security scans + release.yml.
- Add backend + frontend to compose (`depends_on: service_healthy`, `read_only`, tmpfs, non-root). Only frontend :3000, grafana :3001, and sim :8000 are published.
- `.github/workflows/ci.yml`: backend (ruff, mypy, pytest unit), frontend (lint, build), docker build of both, gitleaks, pip-audit, pnpm audit (high), trivy image scan (critical fails the build).
- CI **deploy + health-check** job (the brief's Source → Build → Test → Package → **Deploy → Health check**): after the docker builds, `cp .env.example .env` with throwaway CI secrets, `docker compose -f infra/docker-compose.yml --profile sim up -d --wait`, then `curl -f localhost:3000/api/health` and `curl -f localhost:8000/v1/health`, and `docker compose logs` on failure.
- `.github/workflows/release.yml` (on tag `v*`): build + push images to GHCR with the version tag, so a rollback means redeploying the previous tag.
- Done when: `make up` runs the full stack, and a PR shows green CI.

### SA-03 · Auth & roles `[x]`
Sessions 2 · Wave 2 · Depends: RG-03 · Unblocks: RG-06, SA-06, AR-07
- `api/routes_auth.py` + `api/deps.py`: argon2 (argon2-cffi) password hashes, JWT (pyjwt) in an httpOnly SameSite=Strict cookie (8h), `require_role("operator")` dependency. Seed an admin from `ADMIN_PASSWORD` at startup, plus a CLI to add users.
- slowapi rate limit on login (5/min) and decision endpoints. CORS only `CORS_ORIGIN`. Security headers middleware.
- Done when: tests show 401 without a cookie, 403 for the wrong role, and 429 on login brute force.

### SA-04 · Observability `[x]`
Sessions 2 · Wave 3 · Depends: RG-04
- `app/obs/metrics.py`: instrumentator + every metric in ARCHITECTURE.md, with helper functions others call (`record_fallback(component)`, etc.).
- Prometheus scrape config (backend, and node-exporter/cAdvisor for CPU/mem). Grafana provisioned dashboards (JSON in repo): **App** (req rate, p50/p95/p99, errors), **Simulator link** (latency, breaker, stale, 503s), **Intelligence** (MAE, confidence, alerts, decisions, fallbacks), **Business** (service level, unmet L). Alert rules: breaker open, error rate > 5%.
- Done when: all 4 dashboards show live data after `make up` + `make sim-run`.

### SA-05 · GenAI explanations `[x]`
Sessions 1 · Wave 3 · Depends: RS-04
- `intel/explain.py`: Claude API (`LLM_MODEL`, anthropic SDK) with a 5s timeout. The prompt gets structured facts only (reason, signals, constraints, impact) and returns ≤ 3 sentences for an operator. Also `summarize_incident(alerts, snap)`, served by Ragib's `GET /api/incidents/summary` (CONTRACTS `IncidentSummary`) and shown on the alerts page. No key or error means a deterministic template (`source="template"`) + `record_fallback("llm")`.
- **Never block the tick loop:** `explain()` returns the template immediately and starts the LLM call in the background; the result is cached by (recommendation id, `updated_tick`), then `state.updated` is published so the UI refetches. `summarize_incident` is cached by the set of active alert ids.
- Done when: it works with and without `ANTHROPIC_API_KEY`, and tests cover the template path.

### SA-06 · Chaos API `[x]`
Sessions 1 · Wave 3 · Depends: SA-03
- `app/chaos/`: admin-only `/api/chaos/event|fault|clear` → proxies to sim `/admin/*` with validated bodies (Pydantic enums from SIMULATOR.md). Every call is written to audit_log. Add `infra/scripts/demo_crisis.sh` running the PLAN.md crisis script via curl.
- Done when: an admin can inject each of the 6 event types + 5 faults, and a viewer gets 403.

### SA-07 · Load test `[x]`
Sessions 1 · Wave 4 · Depends: RG-05, SA-03 (endpoints need a login cookie)
- `loadtest/decision.js` (k6): log in **once** in `setup()` (login is rate-limited to 5/min) with a `viewer` user from env, and pass the cookie to every VU. Scenarios `/api/state`, `/api/recommendations`, `/api/health`. Ramp 1 → 10 → 50 → 100 VUs, 30s stages. Thresholds p95 < 300ms, errors < 1%. Second run with sim `latency` fault active.
- `loadtest/RESULTS.md`: avg/p50/p95/p99, RPS, error rate, max VUs, CPU/mem (Grafana screenshot), the bottleneck found, and what we changed.
- Done when: RESULTS.md is committed with real numbers from both runs.

---
## Log (newest last: date · task · what changed · notes for next task)
2026-09-29 · SA-01 · compose: postgres:17 (localhost-only port, healthcheck, volume), prometheus v2.55.1, grafana 11.3.1 on :3001, networks internal/public, secrets only to backend+postgres; Makefile: `make env` (random secrets via scripts/make_env.py), `infra-up`, `db-migrate`, --env-file .env. Verified: sim health ok, grafana 200, postgres healthy · Next: SA-02 (compose app build + CI).
2026-09-29 · SA-02 · backend+frontend in compose (healthchecks, read_only, non-root, frontend healthcheck); backend Dockerfile: uv 0.12.20 binary + python:3.12-slim, `--frozen`, venv and code in separate layers (code change ≠ +600 MB), root-owned code, bytecode precompiled, entrypoint runs alembic; CI: backend (ruff, mypy, alembic, pytest w/ postgres service), frontend (lint, build), security (gitleaks, pip-audit, pnpm audit high), package-deploy (compose build → trivy CRITICAL → up --wait → health via :3000 + :8000, logs on failure); release.yml tag v* → GHCR; `make deploy VERSION=` (rollback = previous tag). Verified locally: `make up` → 6 services healthy, /api/health all ok via nginx, SSE through proxy, SPA routes 200 · Not yet verified: CI on GitHub (needs a push) · Gotcha: disk filled up (49 GB); run `docker image prune -f` after rebuilds · Next: SA-03 auth.
2026-09-29 · SA-03 · api/security.py (argon2id, JWT HS256 cookie httpOnly+SameSite=Strict 8h, in-memory sliding-window limiter), api/users.py (DB write-through + memory mirror, admin seeded/rotated from ADMIN_PASSWORD, CLI `make user-add`), api/deps.py (current_user, require_role, Operator/Admin aliases, reader honoring AUTH_READS, rate_limit); routes: decisions=operator (30/min), PUT mode=admin, actor = real username, audit for login/logout/failed/mode; security headers; error handler keeps headers (Retry-After). 9 auth tests (401/403/429, forged/expired/unknown-role tokens, no user enumeration, cookie flags). 49 tests green. Live via :3000: 401 without cookie, admin login OK · AUTH_READS=false until AR-07 login page · Next: SA-04 observability.
2026-09-29 · SA-04 · obs/metrics.py (instrumentator http_* + sim_requests_total/latency/breaker/stale/stream/tick, degraded_mode, database_up, forecast_mae/mape (1-step, scored vs actual demand), recommendation_confidence, alerts_total/active, decisions_total, fallback_activations_total, pipeline_duration, llm_*, service_level/unmet/served/failures/in-transit); hooks in client, store, pipeline, decisions; prometheus: node-exporter (host CPU/mem) + 6 alert rules; Grafana: 4 dashboards (App & System, Simulator link, Intelligence, Business) generated by infra/grafana/make_dashboards.py; test: every dashboard query uses an exposed metric. Live: all 44 panels have data; injected outage → breaker/degraded/4 alerts visible. Fixed: breaker-open loop spun ~2500 local rejections per outage → now skips until half-open.
2026-09-29 · SA-05 · intel/explain.py LLMExplainer: template instantly, Claude (claude-haiku-4-5, 5s timeout, max_retries=0) in background, cache by meaningful facts (route, qty/500 L, hours, risk) not per tick, 2 in flight, 20/min budget; incident summary via sync client in the worker thread; every failure (no key/timeout/429/4xx-5xx/connection/refusal/empty) → template + fallback metric; 9 tests with fake clients. Found+fixed: Compose read `KEY=  # comment` as the value (the comment was sent as the API key → 401) → .env.example has no inline comments (guard test), user .env cleaned. Not verified with a real key (none configured) · Next: SA-06 chaos API.
2026-09-29 · SA-06 · chaos/routes.py: admin-only POST /api/chaos/event|fault|clear + GET /api/chaos/status, strict Pydantic bodies (6 event + 5 fault types, params allowed per type, ranges, fuel enum), ids checked against the live world, start_tick defaults to now, 30/min, audit row per call (actor, body, result/error); client.admin() skips breaker/retries so Clear works during an outage; infra/scripts/demo_crisis.sh + `make chaos-demo S=1..4|clear` (logs in via API, password never on the command line). 9 tests. Live: events SCHEDULED→ACTIVE, unknown id → 422, no cookie → 401, unavailable fault → breaker open → Clear → recovered · AR-07 is now unblocked (chaos panel can call these) · Next: SA-07 load test.
2026-09-29 · SA-07 · (done by Ragib) k6 decision.js (login once in setup, 3 read endpoints, 1→10→50→100 VUs, STAGE env for short runs) + run.sh (user, chaos-API latency fault, CPU/mem CSV) · 100 VUs: p95 89 ms baseline, 31 ms with 500 ms sim latency, 0 % errors · bottleneck: /api/health probed the sim per request → p95 3 s + sim DB pool exhausted/hung → shared 2 s single-flight probe (routes.py + test) · ran on a local backend without Postgres (Docker Hub pulls stalled): re-run `loadtest/run.sh baseline` on `make up` + take a Grafana screenshot if time allows
