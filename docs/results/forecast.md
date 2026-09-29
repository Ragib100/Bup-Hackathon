# Forecast results (RS-02)

Model: `backend/app/intel/forecast.py` (version `baseline-2`). Evaluation: `backend/app/intel/evaluate.py`.
Reproduce: `cd backend && uv run pytest tests/test_intel_forecast.py -s` (prints every number below).

**Method.** Every full state stored in the fixtures (49 per fixture, every 4 ticks over 2 sim days) is replayed as the
live `Snapshot`, with the last 1,200 demand rows the client would have fetched. The forecast for the next 32 rows (8 h)
is scored against the demand the simulator actually produced. Data: `tests/fixtures/baseline.json`, `spike.json`
(recorded from the published image, seed 12345; see `data-notes.md`).

## Accuracy on the baseline scenario
MAE in liters per 15-min row, and as % of demand. "Band" = share of actual rows inside the UI's mean ± 1.28σ band.

| profile | 1-step MAE | horizon (8 h) MAE | band |
|---|---|---|---|
| highway | 6.37 L (6.3 %) | 6.37 L (6.2 %) | 0.72 |
| industrial | 2.52 L (3.5 %) | 2.89 L (3.9 %) | 0.76 |
| regional | 3.43 L (5.0 %) | 3.51 L (4.9 %) | 0.76 |
| urban_high | 4.43 L (5.5 %) | 4.14 L (5.0 %) | 0.74 |
| **all** | **4.18 L (5.2 %)** | **4.23 L (5.1 %)** | **0.74** |

This is the **noise floor**: the simulator adds uniform noise of ±n (n = 0.08–0.12), whose mean absolute size is
n/2 ≈ 4–6 %, so no model can do meaningfully better on average. The band holds 74 % of rows, exactly the theoretical
value for uniform noise within ±1.28σ (σ = n/√3), so the risk engine's uncertainty is calibrated too.

## Against reference models (8 h horizon MAE, L/row)
| fixture | ours | naive formula | persistence |
|---|---|---|---|
| baseline | **4.23** | 6.00 | 31.24 |
| spike | **4.36** | 11.10 | 32.75 |
| spike, states 80–124 (around the spike) | **4.9 %** | 27.5 % | — |

- *naive formula*: the published formula × the station's current multiplier, starting one row late (the old model's
  timing). *persistence*: repeat the last observed row.
- The gap on the spike fixture is the event handling: we read `demand_spike` windows from `/v1/events`, so a scheduled
  spike is in the forecast **before it starts**, and it drops out exactly at `end_tick`.

## What the model does (and why)
| choice | reason (evidence in `data-notes.md`) |
|---|---|
| `mean[0]` = demand row T (not T+1) | At sim tick T the inventory already reflects rows < T; the next step consumes row T. Verified: inventory = start − rows < T exactly. |
| std = mean × n/√3 | Noise is uniform ±n, not normal with std n. The old std was 1.7× too wide, which inflated stockout probabilities. |
| spikes from `/v1/events`, `[start_tick, end_tick]` inclusive | Station multipliers lag one tick and can't see scheduled events. The base multiplier is recovered by dividing out active spikes (no double counting mid-spike). |
| calibration only when significant | The recent-demand/prior ratio is used only if it's beyond 2 standard errors of the noise. On the known world it stays 1.0 (>90 % of states); a world with 30 % more demand is corrected to ×1.3. |
| unknown profile → learned per-hour-of-day rate | Judge rule: never depend on the prior. With history only, error is **5.5 %** (states 100–192), close to knowing the profile. |

## Known limits
- Unannounced demand changes (no event) are picked up by calibration after a few rows, not instantly. Detection (RS-05)
  covers that case.
- Overlapping spikes are assumed to multiply. The fixtures only contain a single spike.
- RS-07 (learned residual) can only add value where there's structure left beyond the noise floor above.

## Learned residual (RS-07)
`residual-1` = EWMA of the baseline's relative error per (station, fuel, hour of day), shrunk and significance-gated, multiplied onto `baseline-2`. Tuned by `scripts/train_residual.py` (α=0.3, k=1.0, z=2.0); file `backend/models/residual.json`.

Horizon MAE (L per demand row, 32-row horizon, every recorded state):

| world | baseline | baseline + residual | change |
|---|---|---|---|
| baseline | 4.2 | 4.2 | +0.4% |
| spike | 4.4 | 4.4 | +0.4% |
| reshaped | 16.9 | 11.0 | -35.1% |

On the published world the baseline is already at the simulator's noise floor, so the residual stays (almost) silent by design. On a world whose daily shape differs from the published hour factors (`reshaped`: lunch peak ×1.35, evening ×0.75), one calibration ratio cannot fix the shape and the residual removes most of that error. Missing/broken model file or any error → plain baseline (`fallback_activations_total{component="forecast_model"}`). Version in use: Prometheus `forecast_model_info{version}` and the station page (`model.version`).
