# Data notes (RS-01)

Recorded from the published simulator image (`bup-fuel-supply-simulator:1.0.0`, scenario `baseline`, seed 12345), 192 ticks (2 sim days), **no allocations**.
Fixtures: `backend/tests/fixtures/baseline.json`, `spike.json` (demand_spike ×1.8 on region-dhaka, start 100, 24 ticks).
Re-record: `cd backend && uv run scripts/record_fixtures.py` · Re-analyse: `uv run python scripts/analyze_fixtures.py` (prints every table below).

## 1. Demand formula: confirmed
`demand/tick = daily/96 × hour_factor(profile, hour) × region_factor × demand_multiplier × (1 + noise)`

Ratio = actual demand / formula without noise, over 192 rows per (profile, fuel):

| profile | fuel | mean ratio | std | min | max | doc noise |
|---|---|---|---|---|---|---|
| highway | D / P / O | 0.999 / 0.998 / 0.998 | 0.071 / 0.069 / 0.073 | 0.880 | 1.120 | 0.12 |
| industrial | D / P / O | 1.001 / 1.000 / 1.007 | 0.046 / 0.045 / 0.044 | 0.920 | 1.080 | 0.08 |
| regional | D / P / O | 1.002 / 1.007 / 0.997 | 0.057 / 0.057 / 0.057 | 0.900 | 1.100 | 0.10 |
| urban_high | D / P / O | 1.001 / 1.001 / 0.999 | 0.058 / 0.060 / 0.057 | 0.900 | 1.099 | 0.10 |

- Mean ratio is 1.00 everywhere, so the daily totals, region factors (chattogram 1.08) and profile mapping in SIMULATOR.md are right.
- **Noise is uniform in [−n, +n]**, not normal. Min/max hit exactly ±n, and std ≈ n/√3 (0.12→0.069, 0.10→0.058, 0.08→0.046).
  → Forecast std per tick = mean × n/√3. Over k ticks (independent noise) std = sqrt(Σ(mean_i × n/√3)²).
- **Hour = hour of the row's `sim_time`** (tick start; tick 0 = 00:00). Shifting by ±1 hour raises the ratio std from 0.059 to 0.36, so there's no off-by-one.
- Hour windows in SIMULATOR.md are right, with **end hours inclusive**: highway 06–09 & 16–20, urban_high 07–09 & 16–20, regional 07–20, industrial 06–17. Observed/expected per hour was within 5 % for all 96 (profile, hour) cells.

## 2. Events: timing (spike fixture)
- Demand rows are ×1.8 for ticks **100…124 inclusive = duration + 1 rows**. `/v1/events` shows `start_tick=100, end_tick=124`, so the rule is `start_tick ≤ row.tick ≤ end_tick`.
- Only region-dhaka stations were affected (mirpur, tongi); chattogram was unchanged (ratio 1.000).
- **Lag:** demand row `t` is produced by the step from `t` to `t+1`. When `/v1/instance.tick == T`, the station `demand_multiplier` and event `status` describe row `T−1`. At T=100 the event still says SCHEDULED and the multiplier is 1.0, even though row 100 will already be spiked.
  → The forecast must read `/v1/events` (start/end_tick) to apply a multiplier to future ticks, not only the current `station.demand_multiplier`. Detection sees the spike in the first spiked row (available at T=101).

## 3. Stockouts with no allocations
With no allocations, every one of the 12 station×fuel pairs runs dry within 2 days. Service level ends at **0.461** (100,452 L unmet; with the spike, 0.445 and 107,118 L).

| station | fuel | start L | first unmet tick | sim time |
|---|---|---|---|---|
| tongi | DIESEL | 11,000 | **65** | day 1 16:15 (first) |
| karnaphuli | DIESEL | 8,500 | 74 | day 1 18:30 |
| karnaphuli | OCTANE | 5,200 | 76 | day 1 19:00 |
| karnaphuli | PETROL | 9,500 | 79 | day 1 19:45 |
| coxsbazar | PETROL | 7,500 | 82 | day 1 20:30 |
| mirpur | PETROL | 9,000 | 83 | day 1 20:45 |
| mirpur | OCTANE | 5,000 | 87 | day 1 21:45 |
| coxsbazar | DIESEL | 7,500 | 91 | day 1 22:45 |
| coxsbazar | OCTANE | 4,200 | 108 | day 2 03:00 |
| mirpur | DIESEL | 9,000 | 111 | day 2 03:45 |
| tongi | PETROL | 6,000 | 133 | day 2 09:15 |
| tongi | OCTANE | 3,500 | 149 | day 2 13:15 |

- The spike pulls mirpur DIESEL forward 111→106, tongi PETROL 133→124 and tongi OCTANE 149→140.
- The risk engine (RS-03) must raise critical **before tick 65** on the baseline (tongi DIESEL, industrial daytime ×1.55).
- Served = min(demand, inventory). A partly served tick leaves inventory at 0.

## 4. Supply and depots
- 22 arrivals at depots only: 4 at ticks 12–20, then waves of 6 at 64–84, 128–148, 192–212 (every 64 ticks, 4 ticks apart).
- **Depot inventory is capped at capacity, and the overflow is lost.** With no allocations, 32 kL was wasted in 2 days (gazipur D 12k, P 9k; patiya D 6k, O 5k).
  → Shipping out of a nearly full depot before a wave arrives is free value. The optimizer (RS-06) should account for this.

## 5. Implications for the intel code
| Task | Use |
|---|---|
| RS-02 forecast | Analytic mean is exact in expectation; std = mean × noise/√3; apply event multipliers from `/v1/events` on `[start_tick, end_tick]` inclusive. Keep the profile tables only as a prior; fall back to the recent per-(station, fuel, hour) mean for unknown profiles. |
| RS-03 risk | First real stockout is tick 65 on the baseline, so the critical alert must come before it. Noise is small (≤ 7 % std), so most risk comes from the mean, not variance. |
| RS-05 detect | Residual z-score with uniform noise: \|ratio−1\| > n is impossible without an event, so any row outside ±n is a strong signal. A ×1.8 spike is detectable from 1 row. |
| RS-06 optimize | Avoid depot overflow; waves arrive every 64 ticks. |

## Corrections to SIMULATOR.md
1. Noise is uniform ±n (std n/√3), not "noise level" as std.
2. An event affects `duration_ticks + 1` rows (`end_tick` inclusive).
3. State/event status lag demand rows by one tick.
4. Depot arrivals are clipped at capacity.

## 6. Open questions (need a live sim): `backend/scripts/probe_sim.py`
Not answerable from the no-allocation fixtures. Run `cd backend && uv run scripts/probe_sim.py` (it resets the sim) → `docs/results/sim-probes.md`:
- A. Is depot stock taken at creation (PENDING) or at departure? Real departure/arrival ticks; replay returns 200 or 201?
- B. What does dispatch capacity "per tick" count?
- C. Does `depot_constraint` change anything measurable? (sets the CONSTRAINED 50% policy in ARCHITECTURE.md)
- D. The capacity check ignores in-transit: is fuel above station capacity lost on arrival?
