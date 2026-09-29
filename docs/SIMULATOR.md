# Simulator contract (condensed from Integration Guide)

Image `asifmahmoud414/bup-fuel-supply-simulator:1.0.0`, port 8000. Env: `SIMULATION_SPEED`=8 ticks/s, `TICK_MINUTES`=15, `SIMULATOR_START_MODE`=paused|running.
Deterministic: same seed + actions + events gives identical state. Scenario is baked in (baseline, no preloaded events). Single tenant. Do not modify it.

## Read endpoints (/v1, all fault-injectable except /health)
| GET | Notes |
|---|---|
| /v1/health | `{status, database, simulation:{status,tick}}`. Bypasses faults. Use as liveness. |
| /v1/instance | `{id,scenario_id,seed,sim_time,tick,tick_minutes,status: PAUSED\|RUNNING}` |
| /v1/regions | `{id,name,demand_factor}` |
| /v1/depots[/{id}] | `{id,name,region_id,status: OPEN\|CONSTRAINED,dispatch_capacity_per_tick,capacity{D,P,O},inventory{D,P,O}}` |
| /v1/stations[/{id}] | `{id,name,region_id,status: OPEN\|OUTAGE,demand_profile,demand_multiplier,capacity{},inventory{}}` |
| /v1/routes | `{id,source_depot_id,destination_station_id,transit_ticks,max_shipment,status: AVAILABLE\|DISRUPTED}` |
| /v1/supply-arrivals | `{id,depot_id,fuel_type,quantity,planned_tick,actual_tick,status: SCHEDULED\|DELAYED\|ARRIVED}` asc by planned_tick |
| /v1/events | `{id,type,start_tick,end_tick,status: SCHEDULED\|ACTIVE\|RESOLVED,parameters}` id-desc |
| /v1/allocations | full allocation objects, id-desc |
| /v1/demand-history?station_id=&limit= | limit 1–2000 (def 200). ALWAYS pass limit. 12 rows/tick: `{station_id,fuel_type,tick,sim_time,demand_liters,served_liters,unmet_liters}` |
| /v1/metrics | `{served_demand_liters,unmet_demand_liters,service_level,allocation_liters,allocation_failures}` |
| /v1/stream | SSE, see below |

Fuel keys: `DIESEL`, `PETROL`, `OCTANE`.

## Write: POST /v1/allocations
Body: `{idempotency_key (1–150, body not header), source_depot_id, destination_station_id, route_id, fuel_type, quantity (>0, ≤ max_shipment)}`
Validation order (first failure wins): idempotency → 404 NOT_FOUND → 409 ROUTE_MISMATCH → DEPOT_CLOSED → STATION_CLOSED → ROUTE_DISRUPTED → ROUTE_CAPACITY_EXCEEDED → INSUFFICIENT_INVENTORY → DISPATCH_CAPACITY_EXCEEDED (depot in-flight + pending this tick + qty > dispatch cap) → DESTINATION_CAPACITY_EXCEEDED (station inv + qty > cap; **in-transit is not counted, so we must count it ourselves**).
- 201 returns status PENDING. Lifecycle: PENDING → IN_TRANSIT (departure_tick) → ARRIVED | FAILED (route disrupted at departure) | CANCELLED.
  Guide example: created t5 → departs t6 → arrives t8 (= departure + transit_ticks). PENDING has `expected_arrival_tick: null`, so estimate `created_tick + 1 + transit_ticks` (`Snapshot.arrival_tick()`). Depot inventory is taken at creation (cancel "refunds" it).
- Idempotency: same key + same body returns the existing allocation. **The guide says 201 (§5.4) but 200 in its status table (§9), so accept any 2xx.** Same key + different body returns 409 IDEMPOTENCY_KEY_MISMATCH. Keys are never freed, even after cancel.
- `POST /v1/allocations/{id}/cancel`: PENDING only, refunds depot inventory. Errors: 404 ALLOCATION_NOT_FOUND, 409 CANNOT_CANCEL.
- 422 = Pydantic validation error (`{"detail":[...]}`).

## Error shapes
- Domain: `{"detail":{"code":"UPPER_SNAKE","message":"..."}}`
- Fault: `{"error":{"code":"FAULT_INJECTED","message":"..."}}` (503). Exception: the stream_disconnect fault uses `detail`.
- Stale: header `X-Simulator-Stale: true` on /v1 GETs. Mark data stale and block auto-submit.

## SSE /v1/stream
`: connected`, then `event: <name>\ndata: <json>`. Keepalive every 15s (silence is normal). Queue holds 200 events; a slow reader is dropped silently. No Last-Event-ID, so on reconnect re-GET everything.
Events and their `data`:
- `simulation.tick` → `{tick, sim_time}`
- `allocation.status_changed` → **the allocation object itself** (same shape as GET /v1/allocations items, not wrapped in `{allocation: …}`)
- `inventory.updated` → `{entity_type: "depot", entity_id, inventory}`. **Depots only**: station inventory changes send no event, so re-GET /v1/stations every tick.
- `simulator.notice` → `{message}` or `{level: "error", message}`. Sent on `/admin/reset`, so treat it as "re-GET everything".

## Admin (bypasses faults)
Guide update: our app **may** call /admin for self-test scenarios. We expose this only through the admin-only chaos panel and never in the decision path.
`POST /admin/run|pause|toggle|step|reset`. `step` advances exactly 1 tick, even while paused, so use it for deterministic tests.
`POST /admin/events {type,start_tick,duration_ticks>0,parameters}`:
| type | params | effect / undo |
|---|---|---|
| demand_spike | multiplier(1.5), station_ids[], region_ids[] | station demand_multiplier ×m, ÷m on resolve |
| route_disruption | route_ids[] | route DISRUPTED, restored |
| station_outage | station_ids[] | station OUTAGE (served=0), restored |
| depot_constraint | depot_ids[] | depot CONSTRAINED (still shippable; guide only says it "signals reduced capacity"; our policy is in ARCHITECTURE.md), restored |
| shipment_delay | delay_ticks(2), depot_ids[], fuel_types[] | planned_tick += d, DELAYED. One-shot, no undo |
| supply_shortfall | factor(0.5), depot_ids[], fuel_types[] | arrival qty ×f. One-shot, no undo |
An empty filter list means all entities.
`POST /admin/faults {type,duration_seconds 1–3600,parameters}`: `latency{delay_ms:500}` · `unavailable` · `error_rate{rate:0.25}` · `stale_data` · `stream_disconnect`. `POST /admin/faults/clear`. `GET /admin/audit?limit=` (1–1000), `/admin/faults`, `/admin/events`.

## World (fixed)
Tick = 15 min, so there are 96 ticks per day. Start sim_time 2026-01-01T00:00Z. Seed 12345.
Regions: dhaka ×1.00, chattogram ×1.08.
| Depot | region | dispatch/tick | cap D/P/O | init D/P/O |
|---|---|---|---|---|
| depot-gazipur | dhaka | 12,000 | 90k/70k/45k | 60k/45k/26k |
| depot-patiya | chattogram | 11,000 | 85k/65k/40k | 55k/42k/24k |

| Station | region | profile | cap D/P/O | init D/P/O |
|---|---|---|---|---|
| station-mirpur | dhaka | urban_high | 15k/14k/9k | 9k/9k/5k |
| station-tongi | dhaka | industrial | 18k/9k/6k | 11k/6k/3.5k |
| station-karnaphuli | chattogram | highway | 14k/15k/9k | 8.5k/9.5k/5.2k |
| station-coxsbazar | chattogram | regional | 12k/12k/7k | 7.5k/7.5k/4.2k |

| Route | transit ticks | max_shipment |
|---|---|---|
| route-gazipur-mirpur | 2 | 7,000 |
| route-gazipur-tongi | 2 | 6,500 |
| route-patiya-karnaphuli | 2 | 7,000 |
| route-patiya-coxsbazar | 3 | 6,000 |
| route-gazipur-karnaphuli (cross-region backup) | 4 | 5,000 |
| route-patiya-mirpur (cross-region backup) | 4 | 5,000 |

Daily demand L (D/P/O, noise): urban_high 8.5k/10.5k/5.6k 0.10 · industrial 14k/4.5k/2.2k 0.08 · highway 10.5k/11k/6.2k 0.12 · regional 7.2k/7.6k/3.6k 0.10.
Hour factors: industrial 06–17:59 1.55 else 0.45 · highway 06–09 & 16–20 1.35 else 0.75 · urban_high 07–09 & 16–20 1.45 else 0.70 · regional 07–20:59 1.25 else 0.65.
Model: demand/tick ≈ daily/96 × hour_factor × region_factor × station.demand_multiplier × (1+noise). The forecast baseline can be analytic; learn the residual.
Supply: 22 arrivals. 4 initial at ticks 12–20, then 18 recurring every 64 ticks (~16 sim hours), each sized to ~1 day of regional demand.
Source: `main docs/…Integration_Guide_Final(Update).docx` (supersedes the PDF).
