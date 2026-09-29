# Load test results (SA-07)

**Result:** the read API passes both runs with 100 concurrent users: **p95 = 89 ms** at baseline and **31 ms** with the sim latency fault on, and **0 % errors**. The test also found a real bottleneck. Before the fix, `/api/health` hit p95 = 3 s and knocked the (single-worker) simulator over. It is fixed now, and the fix is covered by a test.

## Setup
- **Script:** `loadtest/decision.js` (k6). It logs in **once** in `setup()` (login is rate-limited to 5/min) and every virtual user (VU) reuses that cookie. Each iteration is one "dashboard refresh": `GET /api/state`, `/api/recommendations` and `/api/health`, then 1 s of think time.
- **Load:** ramp 1 → 10 → 50 → 100 VUs, hold at 100, ramp down. **Thresholds:** p95 < 300 ms (overall and per endpoint) and errors < 1 %.
- **Runner:** `loadtest/run.sh baseline|latency`. It creates the user, injects/clears the fault through **our** admin chaos API, and samples CPU/mem every 5 s.
- **Environment (2026-09-29, one laptop):** simulator `asifmahmoud414/bup-fuel-supply-simulator:1.0.0` in Docker, RUNNING. The backend ran locally as one uvicorn worker, like the container: `AUTH_READS=true`, no Postgres (in-memory mode), k6 → `http://localhost:8080`.
  - Why not `make up`: that day Docker Hub pulls stalled (about 260 ms ping with packet loss), so the postgres/node/python images could not be downloaded.
  - Without the DB there are no CLI users, so the test logged in as `admin`. The read path is identical for every role.
  - CPU/mem comes from `docker stats` (sim) and `top` (backend) in `results/*-resources.csv` instead of a Grafana screenshot (Grafana was not up for the same reason).
- **Stage length:** the before-fix run used the full 30 s stages (2 m 15 s). The after-fix runs used `STAGE=10s` (45 s each) to keep them short. Both reach and hold 100 VUs.

## Numbers
| Run | VUs max | Requests | RPS | avg | p50 | p95 | p99 | max | `/api/health` p95 | Errors | Sim CPU / mem (peak) | Backend CPU / mem (peak) | Thresholds |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Baseline, **before fix** | 100 | 13 159 | 96.9 | 214 ms | 9.7 ms | **3009 ms** | 3033 ms | 4995 ms | **3026 ms** | 0.00 % | 91 % / 121 MiB | 55 % / 130 MiB | ✗ p95 |
| Baseline, after fix | 100 | 6 697 | 147.7 | 23.5 ms | 9.1 ms | **88.8 ms** | 164.7 ms | 189 ms | 74.5 ms | 0.00 % | 73 % / 77 MiB | 44 % / 139 MiB | ✓ |
| Sim `latency` fault (500 ms), after fix | 100 | 6 985 | 153.0 | 9.7 ms | 4.7 ms | **30.7 ms** | 99.7 ms | 117 ms | 30.8 ms | 0.00 % | 41 % / 81 MiB | 32 % / 142 MiB | ✓ |

- **Where the evidence is:** `results/<run>-summary.txt` (the k6 output), `results/<run>-summary.json` (all metrics) and `results/<run>-resources.csv` (CPU/mem every 5 s).
- **Proof that the fault was active:** the sim's `/admin/faults` shows `latency {delay_ms: 500}` from 08:10:47 (UTC) until our `chaos.clear` at 08:11:41. That window covers the whole 45 s run. The backend log shows `POST /admin/faults → 201` and the audit event `chaos.fault`.

## Bottleneck found
**`/api/health` probed the simulator on every request.** Each call did `GET /v1/health` on the sim. At 100 VUs that was about 33 extra sim requests per second on top of the tick loop.
- The sim is a single process with a DB pool of 5 + 10 connections. Its CPU hit 91 %, requests queued, and our 3 s client timeout fired. Health p95 was exactly the timeout (3 s), and those responses wrongly said **"simulator: down"** even though the sim was only busy.
- Worse, right at the 100-VU peak the sim logged `QueuePool limit of size 5 overflow 10 reached` (564 times) and **stayed hung** until it was restarted. Our health page alone could have taken down the judges' simulator.
- `/api/state` and `/api/recommendations` were fine all along (p95 about 25–40 ms), because they read the in-memory snapshot and never call the sim.

## What we changed
- `backend/app/api/routes.py`: `_probe_sim()` shares **one** `/v1/health` probe per 2 s across all callers. An `asyncio.Lock` makes it single-flight, and the result or error is cached, so the sim load no longer grows with our traffic.
- `backend/tests/test_api.py::test_health_probe_is_shared_under_load`: 20 concurrent health calls → exactly 1 sim call.
- **After the fix:** health p95 went 3026 → 74 ms, overall p95 went 3009 → 89 ms, and RPS went 97 → 148 (fewer VUs stuck waiting). Sim peak CPU went 91 → 73 %, with 0 pool errors.

## Why the latency run is *faster*
The 500 ms fault slows only calls **to the sim**. User requests are served from the snapshot, so they are unaffected, which is the resilience design working as intended. The tick loop simply refreshes more slowly while the fault is on. That leaves more CPU for requests (backend 44 → 32 %, sim 73 → 41 %), so latency drops.

## Reproduce
```bash
make up                                  # full stack (or: sim in Docker + `make dev-backend`)
loadtest/run.sh baseline                 # creates a `loadtest` viewer; 30 s stages
loadtest/run.sh latency                  # same, with the sim latency fault injected + cleared
# quick local variant used above:
STAGE=10s LT_USER=admin BASE=http://localhost:8080 loadtest/run.sh baseline
```
