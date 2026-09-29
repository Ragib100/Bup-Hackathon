# Decision log
Format: `YYYY-MM-DD | decision | why`. Newest last. One line each.

2026-09-29 | Python/FastAPI backend | same ecosystem as sim + ML libs; Pydantic gives strict input validation
2026-09-29 | Single backend service (modular monolith) | fewer failure points; modules split cleanly later if needed
2026-09-29 | PostgreSQL only, no Redis | snapshots + audit need durability; in-process cache is enough for last-known-good
2026-09-29 | OR-Tools LP + greedy fallback | explainable, fast (<100ms); greedy is baseline + resilience fallback
2026-09-29 | Analytic forecast baseline + learned residual | demand formula is published; ML only corrects noise/spikes
2026-09-29 | Claude Haiku 4.5 for explanations, template fallback | cheap/fast; LLM never on critical path
2026-09-29 | ~~React+Vite SPA~~ → replaced by Next.js below | —
2026-09-29 | k6 for load tests | single binary, scriptable, clean p95/p99 output
2026-09-29 | uv (Python), pnpm (JS) | fast, lockfile-reproducible installs
2026-09-29 | 4 owners by area (Ragib backend, Rashed AI/intel, Arafat frontend, Saif devops/sec/obs/LLM-explain) | parallel work, few merge conflicts; CONTRACTS.md + mocks/fixtures decouple them
2026-09-29 | Makefile wrapper for compose/test commands | one short command per action for beginners
2026-09-29 | Hand-rolled retry + circuit breaker instead of tenacity | ~40 lines, fully tested, one dependency fewer
2026-09-29 | Compose sim service named `simulator-api` | identical to organizers' compose, so SIM_BASE_URL is the same in both
2026-09-29 | Postgres 17 (not 16) | image already cached on dev machines; no feature difference for us
2026-09-29 | ESLint 9 + typescript-eslint + react-hooks for frontend lint | catches hook bugs tsc misses; also bans dangerouslySetInnerHTML/localStorage per frontend rules
2026-09-29 | Next.js 16 App Router (React 19), client pages + standalone server; /api proxied by next.config rewrites | team preference; file-based routing; one node container replaces nginx
2026-09-29 | Backend image = python:3.12-slim + copied uv binary (0.12.20) | same uv as uv.lock, one base image to download; venv/code split layers keep rebuilds small
2026-09-29 | In-house sliding-window rate limiter instead of slowapi | works as a FastAPI dependency, keys on (IP, username) for login, contract error shape; slowapi stays unused
2026-09-29 | AUTH_READS flag (default false) | writes are always protected; reads need login only once the login page exists, so the UI keeps working meanwhile
2026-09-29 | node-exporter (host) + backend process metrics, no cAdvisor | covers CPU/memory for the brief with one small image; cAdvisor needs privileged mounts
2026-09-29 | Grafana dashboards generated from infra/grafana/make_dashboards.py | one place to edit 44 panels; JSON committed for provisioning
2026-09-29 | LLM text cached by (rec id, route, qty/500 L, hours, risk) instead of updated_tick | recs refresh every tick; per-tick keys would call Claude several times a second
2026-09-29 | Max 4 simulator requests in flight (semaphore in client.py) | the sim's DB pool is 5+10 and keeps serving requests we gave up on; unbounded parallel retries hung it once in testing
2026-09-29 | /admin calls skip our breaker and retries | the sim's /admin bypasses faults, so "Clear faults" must work while the breaker is open
2026-09-29 | Gemini (free tier, REST via httpx) as an optional LLM provider next to Claude | team has no paid key; no new dependency; same cache/budget/fallback path; 8 calls/min default to stay under the free quota
2026-09-29 | Greedy ranks OPEN before CONSTRAINED, home region before cross-region, then transit; 85% refill target; 5% depot reserve | probes (docs/results/sim-probes.md): sim does not limit CONSTRAINED (our 50% cap is caution), dispatch cap counts PENDING only, overflow on arrival is lost
2026-09-29 | Planner default = greedy, LP (OR-Tools GLOP) behind PLANNER=lp | benchmark: identical in baseline/crisis, greedy 94.0% vs LP 93.1% service under stress (docs/results/optimizer.md)
2026-09-29 | Forecast residual = EWMA per (station, fuel, hour), versioned JSON in backend/models/ (no LightGBM) | +0.4% MAE on the published world (noise floor), −35% on a reshaped day; no new dependency, restart-safe
2026-09-29 | Gemini timeout 20 s, default model gemini-3.8-flash | free tier measured 3–9 s and 503s; calls run in the background; 2.5-flash is closed to new users
2026-09-29 | Optional RL = tabular Q-learning choosing greedy's fill target per state (PLANNER=rl) | simple, trains in minutes on the sim, can never produce an illegal shipment (greedy sizes it), falls back to greedy
