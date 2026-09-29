# Architecture

```
            ┌──────────────────── BUP Simulator :8000 (untouched) ───────────────────┐
            │  /v1 REST (truth)      /v1/stream SSE (hint)      /admin (tests/demo) │
            └───────▲──────────────────────┬─────────────────────────────────────────┘
                    │ httpx: timeout·retry·breaker·stale-check
┌───────────────────┴──────────────────────▼──────────── backend :8080 (FastAPI) ─────┐
│ sim/        client.py (only gateway) · stream.py (SSE listener + reconnect)         │
│ state/      snapshot builder → Postgres (last-known-good for degraded mode)         │
│ intel/      forecast.py  profile baseline + residual model  → demand/tick, σ        │
│             detect.py    z-score/CUSUM on residuals, event & status diffing         │
│             risk.py      hours-to-stockout, stockout probability per station×fuel   │
│             optimize.py  OR-Tools LP (fallback: greedy.py)                          │
│             explain.py   Claude API (fallback: template)                            │
│ decisions/  recommend → approve (operator) → submit (idempotent) → track → audit    │
│ api/        REST + SSE to UI · auth (JWT cookie, roles) · /health · /metrics        │
│ chaos/      admin-only proxy to sim /admin/events|faults (self-test, demo)          │
└──────┬───────────────────────────────┬──────────────────────────────┬──────────────┘
       │                               │                              │
  Postgres 16                   frontend :3000                Prometheus → Grafana
  (snapshots, forecasts,        (Next.js app, node)           (app/system/intel metrics)
   recommendations, audit)
```

## Control loop (per tick)
1. `simulation.tick` SSE event arrives. If SSE is down, poll `/v1/instance` every 2s.
2. Re-GET depots, stations, routes, supply-arrivals, events, allocations, and the last 96 ticks of demand-history. Validate with Pydantic and store a snapshot.
3. Forecast demand for the next H=16 ticks (4h) per station×fuel.
4. Project inventory = current + in-transit arrivals − forecast. Compute hours-to-stockout and P(stockout).
5. Detect anomalies (demand spike, delayed supply, disruption, constrained depot).
6. Optimize allocations under constraints. Output recommendations with impact, confidence, and alternatives.
   **One pending recommendation per (station, fuel).** Each tick it is refreshed in place (same id, `updated_tick` = this tick) and set to `expired` as soon as the planner no longer proposes it.
7. Mode `manual` (default): the operator approves in the UI. Mode `auto`: submit only if confidence ≥ threshold AND data not stale AND breaker closed.
   On approve, first **re-check against the latest snapshot**: `updated_tick` still matches what the operator saw (else 409 `REC_CHANGED`), route AVAILABLE, station OPEN, depot stock + dispatch left, station headroom incl. in-transit. Fail → mark `failed` with the reason and don't POST.
8. Submit with idempotency key `fuelops-r{rec_id}-t{updated_tick}` (same body ⇒ same key; a refreshed recommendation gets a new key). Persist the key before the POST. If the POST times out / 503s, the recommendation stays `approved` and **frozen** (no more refreshes), and is re-submitted each tick with the same key + body until a 2xx (`submitted`) or 4xx (`failed`). Never re-plan it: the first POST may have landed.
9. Track lifecycle through SSE and REST, then audit everything.

## Optimizer (LP)
Vars `x[route,fuel] ≥ 0`. Minimize Σ weighted projected shortfall at t+transit + small transport cost (transit_ticks).
Constraints: x ≤ max_shipment (split if larger); Σ per depot ≤ dispatch_capacity − pending; ≤ depot inventory − reserve for known upcoming need; station inv + in-transit + x ≤ capacity; route AVAILABLE; station OPEN.
Greedy fallback: sort station×fuel by hours-to-stockout, ship min(need, caps) from the nearest AVAILABLE route.
**Default = greedy** (`PLANNER=greedy`): it won `docs/results/optimizer.md` (equal in baseline/crisis, better under stress: urgent-first beats spreading scarce capacity). `PLANNER=lp` runs the LP (`intel/optimize.py`, GLOP, 2 s) with greedy as the counted fallback.

**Depot status policy** (used by greedy and LP):
- `OPEN` → full `dispatch_capacity_per_tick`.
- `CONSTRAINED` → still shippable (sim accepts it), but plan with **50%** of dispatch capacity, rank its routes after routes from OPEN depots, and add `"depot constrained: dispatch capped at 50%"` to the recommendation's constraints. Probed (docs/results/sim-probes.md): the sim does **not** limit CONSTRAINED depots, so the 50% is our own caution, kept because the status signals reduced capacity.
- Any other status (the sim has a `DEPOT_CLOSED` code, so more statuses may exist) → not shippable.

## Resilience matrix
| Failure | Detection | Response |
|---|---|---|
| Sim 503 / timeout | breaker opens after 5 fails | serve last-known-good, UI banner "DEGRADED", pause auto mode, retry with exp backoff + jitter |
| Stale header | `X-Simulator-Stale` | mark snapshot stale, block auto-submit, alert |
| SSE drop / 503 | no event for 45s or error | reconnect with backoff, switch to polling, full re-GET |
| Invalid payload | Pydantic `ValidationError` / non-JSON 2xx, wrapped as `SimInvalidResponse` in client.py | reject, `sim_invalid_response` alert, keep previous snapshot (never crash the loop) |
| Forecast error | exception / NaN | profile baseline, `fallback_activations_total++` |
| Optimizer fail/timeout | 2s timeout | greedy heuristic |
| LLM down | timeout 5s | template explanation |
| Low confidence | conf < 0.6 | require human review |
| DB down | health check | in-memory ring buffer, health = degraded |
| 409 on submit | error code | map to action: split, re-route, wait next tick, re-fetch |
| Approve on a changed rec | `updated_tick` mismatch or re-check fails | 409 `REC_CHANGED` / mark `failed`, UI shows the new version |

## Metrics (Prometheus names)
`http_*` (instrumentator) · `sim_requests_total{endpoint,code}` · `sim_latency_seconds` · `sim_breaker_state` · `sim_stale` · `forecast_mae` · `recommendation_confidence` · `alerts_total{type}` · `decisions_total{mode,result}` · `fallback_activations_total{component}` · `service_level` · `unmet_demand_liters` · plus `forecast_mape`, `degraded_mode`, `database_up`, `sim_stream_connected`, `pipeline_duration_seconds`, `llm_requests_total`. Dashboards: `infra/grafana/make_dashboards.py`; alert rules: `infra/prometheus/alerts.yml`.

## Security
- Secrets in `.env` only, loaded via pydantic-settings. `.env` is gitignored.
- Auth: argon2 password hashes, short-lived JWT in an httpOnly SameSite=Strict cookie. Roles `viewer` < `operator` < `admin`. Approve/submit/cancel requires `operator`. Fault/event injection panel requires `admin`.
- CORS allows only the frontend origin. Rate-limit auth and decision endpoints (slowapi).
- Containers: non-root, read-only root fs, pinned tags, healthchecks. Only frontend and grafana are exposed publicly. DB stays on the internal network.
- CI: gitleaks, pip-audit, pnpm audit, trivy image scan.
