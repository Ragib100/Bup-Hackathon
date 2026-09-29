# Detection results (RS-05)

Code: `backend/app/intel/detect.py`. Reproduce: `cd backend && uv run pytest tests/test_intel_detect.py -s`.
Every tick of the fixtures is rebuilt as the live `Snapshot` (`evaluate.snapshot_at`) and run through
forecast → risk → detect → `Store.sync_alerts`, exactly like the pipeline.

## Demand spike (spike.json: ×1.8 on region-dhaka, rows 100–124)
| tick | what the operator sees |
|---|---|
| 97–100 | **info**: "Demand spike ×1.8 scheduled at tick 100 (in 0.8 h) for Mirpur, Tongi" (announced event, before any demand changes) |
| **101** | **warning** `demand_spike` for Mirpur and Tongi: 1 tick after the first spiked row (requirement ≤ 2). z = 8.2 / 7.7 |
| 101–128 | alert stays open while the recent window is above normal |
| ≤ 130 | resolved automatically (key disappears → `sync_alerts` sets `resolved_at`) |

Chattogram stations never alert. Only the spiked region does.

## How the spike detector works
residual z-score = (mean of the last 4 rows ÷ normal − 1) ÷ standard error, where
- **normal** = profile × hour factor × region × *base* multiplier, **without** spike events, so an announced spike still
  counts as a real demand jump;
- it's taken **relative to the station's own level** over the 24 rows before (median), so a judges' world with 30 %
  more demand everywhere is not a "spike" (tested);
- **standard error** comes from the simulator's noise: uniform ±n → σ = n/√3, combining the 4-row mean and the
  reference level.

| | largest z |
|---|---|
| noise only, every tick of both fixtures (2,200+ windows) | **3.97** |
| a ×1.8 spike's first row | **7.7–8.2** |
| threshold | **5** |

**0 false alarms** over both fixtures. An unannounced jump (×1.6, no event) is detected and labelled
"no announced event" (tested). The simulator's own `demand_multiplier ≥ 1.2` is a second trigger.

## Other alert types
| type | trigger | message adds |
|---|---|---|
| `stockout_risk` (critical) | risk level critical (RS-03) | hours to stockout, probability |
| `supply_delay` | status DELAYED **or** `planned_tick` later than first seen | "delayed by N ticks (h)", new due tick |
| `supply_shortfall` | quantity < 95 % of first seen | from → to liters |
| `route_disrupted` / `station_outage` (critical) / `depot_constrained` | status ≠ AVAILABLE / OPEN | "until tick N" from the event; CONSTRAINED: "planning with 50% dispatch capacity" |
| `data_stale` | `X-Simulator-Stale` | |

Keys are stable per condition (`spike:<station>`, `delay:<arrival>`, `route:<id>`, …), so an ongoing condition never
creates duplicates and clears on its own (tested through `Store.sync_alerts`).
