# Rashed · Intelligence (forecast, risk, detection, optimization)
Owns: `backend/app/intel/` (except `explain.py`), `backend/scripts/`, `backend/models/`, `backend/tests/test_intel.py` (+ any new `backend/tests/test_intel_*.py`), `backend/tests/fixtures/`, `docs/results/`
Start a task: open Claude in the repo folder and type **`I am Rashed. Do RS-01.`**
Total: 7 tasks · 10 sessions. `[ ]` = todo, `[~]` = in progress, `[x]` = merged to main.
All intel functions are **pure** (snapshot in, result out) and must never raise into the pipeline.

---
### RS-01 · Fixture recorder + data notes `[x]`
Sessions 1 · Wave 1 · Depends: none (standalone script) · Unblocks: RS-02
- `backend/scripts/record_fixtures.py` (PEP 723 inline deps, run with `uv run scripts/record_fixtures.py`): `/admin/reset`, then `/admin/step` ×192 (2 days), dumping all /v1 state every tick → `backend/tests/fixtures/baseline.json`. A 2nd run injects `demand_spike` dhaka ×1.8 at tick 100 for 24 → `spike.json`. Keep files < 5 MB (store demand rows + every 4th full state).
- `docs/results/data-notes.md`: check the demand formula in SIMULATOR.md against the real data (per profile/hour), noise level, and when stations run dry with no allocations.
- Also record: does a `depot_constraint` event change anything measurable (dispatch cap, 409s, inventory)? Is depot inventory taken when an allocation is created (PENDING) or when it departs? These set the CONSTRAINED policy numbers in ARCHITECTURE.md.
- Done when: fixtures committed, and notes confirm or correct the formula.

### RS-02 · Forecast baseline `[x]`
Sessions 1 · Wave 2 · Depends: RG-02, RS-01 · Unblocks: RS-03, RS-05
- **Starting point:** MVP in `intel/forecast.py` (profile prior + calibration). Validate with fixtures, report MAE.
- `intel/forecast.py`: analytic mean per (station, fuel, future tick) = daily/96 × hour_factor × region_factor × demand_multiplier. std from the noise level. `source="baseline"`.
- Tests on fixtures: MAE per profile, and the spike fixture shows the multiplier being picked up.
- Done when: MAE is reported in the test output and documented in `docs/results/forecast.md`.

### RS-03 · Risk engine `[x]`
Sessions 2 · Wave 2 · Depends: RS-02 · Unblocks: RS-04
- **Starting point:** MVP in `intel/risk.py`. Add depot risk + tests.
- `intel/risk.py`: projected inventory per tick over the horizon = current + in-transit arrivals (by expected_arrival_tick) − forecast. Outage stations have demand 0. hours_to_stockout, p_stockout (normal approx using cumulative std), level ok/watch/critical (p<0.2 / <0.6 / ≥0.6).
- Also depot risk: upcoming arrivals incl. DELAYED, and depot inventory vs next-24h regional need.
- Done when: unit tests cover in-transit, outage, and delayed supply; on the baseline fixture the first critical alert is before the actual first unmet demand.

### RS-04 · Greedy allocator + recommendation builder `[x]`
Sessions 2 · Wave 2 · Depends: RS-03 · Unblocks: RG-06, RS-06, SA-05
- **Starting point:** MVP in `intel/greedy.py` (+ constraint tests in `tests/test_intel.py`). Split the builder into `recommend.py` if needed.
- `intel/greedy.py`: sort by hours_to_stockout. Pick an AVAILABLE route (home region first, cross-region backup). Follow the **depot status policy** in ARCHITECTURE.md: CONSTRAINED = 50% dispatch cap, ranked after OPEN depots, noted in `constraints`; unknown status = not shippable (today the code treats CONSTRAINED like OPEN). Qty = min(need to reach 85% capacity − in-transit, max_shipment, depot inv − reserve, dispatch left this tick). Respect every 409 rule in SIMULATOR.md so the sim never rejects us.
- `intel/recommend.py`: build `RecommendationIn` with reason, signals, constraints, impact (re-run risk with the shipment added), confidence (from forecast std + data staleness), and 2 alternatives.
- `plan()` = greedy for now. It returns at most one rec per (station, fuel); the pipeline keeps one pending rec per pair and refreshes it in place, so don't dedupe across ticks here.
- Done when: replaying the baseline fixture offline, no recommendation violates a constraint (test asserts this).

### RS-05 · Detection `[x]`
Sessions 1 · Wave 3 · Depends: RS-02
- **Starting point:** MVP in `intel/detect.py`. Add residual z-score spike detection.
- `intel/detect.py`: demand_spike via residual z-score (actual vs baseline without multiplier) over the last 4 ticks. supply_delay/shortfall via a diff of supply-arrivals between snapshots. route/station/depot status changes. Stale data → `data_stale`. `detect()` only returns conditions that are true now, each with a stable `key` (e.g. `spike:<station>`); `Store.sync_alerts()` already dedupes and resolves by key, so keep keys stable across ticks. Keep the current signature (CONTRACTS §3).
- Done when: the spike fixture raises `demand_spike` within ≤2 ticks of start, tests cover each alert type, and a key that disappears is resolved (test through `Store.sync_alerts`).

### RS-06 · LP optimizer + benchmark `[x]`
Sessions 2 · Wave 3 · Depends: RS-04
- `intel/optimize.py` OR-Tools GLOP (model in ARCHITECTURE.md). 2s timeout. On any failure, fall back to greedy and increment `fallback_activations_total{component="optimizer"}`. `engine` field set accordingly.
- `scripts/benchmark.py`: run 2 sim days (reset+step) with greedy auto-mode vs LP auto-mode → service_level, unmet L, failures → `docs/results/optimizer.md` (table). Keep the better one as default.
- Done when: the benchmark table is committed and `plan()` uses the winner with fallback.

### RS-07 · Learned residual + model versioning `[x]`
Sessions 1 · Wave 4 · Depends: RS-02, SA-04
- EWMA (or LightGBM if it clearly wins) on the residual per (station, fuel), added to the baseline. `version` string, saved to `backend/models/`. Expose `forecast_mae`, `recommendation_confidence` metrics. If the model fails, use the baseline (`source="baseline"`).
- Done when: MAE improvement vs baseline is shown in `docs/results/forecast.md`.

---
## Log (newest last: date · task · what changed · notes for next task)
2026-09-29 · RS-01 · record_fixtures.py (baseline.json, spike.json, 0.9 MB each) + analyze_fixtures.py + data-notes.md · formula confirmed; noise is UNIFORM ±n (std n/√3); events cover start..end_tick inclusive; /v1 state lags demand rows by 1 tick; first baseline stockout tongi DIESEL tick 65; pre-existing failing test_plan_reroutes_around_disruption (greedy, RS-04)
2026-09-29 · RS-01 · merged Rashed's branch to main (took main's uv.lock) + scripts/probe_sim.py for the 4 open sim questions (depot stock timing, dispatch cap, depot_constraint, station overflow) · probes NOT run yet (no Docker on this PC): run it where the sim is up, commit docs/results/sim-probes.md, then update ARCHITECTURE depot policy + greedy headroom
2026-09-29 · RS-02 · forecast.py baseline-2: mean[0]=row T (was T+1, risk skipped a tick), std=mean×n/√3 (uniform noise), demand_spike windows from /v1/events (inclusive, forecast before start, no double count), calibration only if >2 SE, unknown profile → per-hour learned rate; app/intel/evaluate.py replays fixtures; MAE 5.1% = noise floor (docs/results/forecast.md) · touched routes.py (forecast ticks T+k, projection T+k+1, source baseline) + metrics.py (1-step key = T): tell Ragib/Saif; RS-07: use evaluate.evaluate() to compare, source="model"
2026-09-29 · RS-03 · risk.py: stock never < 0 (+ unmet L), arrival at A counts after row A-1 (conservative), outage only inside event window, new DepotRisk/assess_depot_risk (24 h cover, delayed, overflow) · baseline: every pair critical 6.75–7.75 h before its stockout, 0 false alarms (docs/results/risk.md) · CONTRACTS §3 updated; depot risk not wired into pipeline yet (RS-05/RS-06 use it); arrival order to confirm with probe_sim.py
2026-09-29 · RS-04 · (done by Saif) ran scripts/probe_sim.py → docs/results/sim-probes.md (dispatch cap = PENDING only, stock taken at creation, CONSTRAINED not limited by the sim, overflow on arrival lost). greedy.py rewritten: Budget (stock − 5% reserve, dispatch × OPEN 1.0 / CONSTRAINED 0.5 − PENDING), unknown depot status not shippable, ranking OPEN > CONSTRAINED, home > cross-region, then transit; qty = min(refill to 85% at arrival, headroom incl. in-transit, route max, stock, dispatch) floored to 100 L, ≥500 L. New recommend.py builds reason/signals/constraints/impact/confidence and always 2 alternatives (route · partial · defer · wait, with risk_after); CONTRACTS Alternative type + frontend types/list updated. tests/test_intel_greedy.py: baseline + spike replay 182 recs, 0 sim-rule violations (checked jointly per tick) · RS-06 LP: reuse greedy.Budget/size() and recommend.build() so LP recs look identical
2026-09-29 · RS-03 fix · arrival timing from sim-probes.md A: arrival tick A lands after row A (was A-1, in-transit counted 1 tick early); PENDING departs on created tick → Snapshot.arrival_tick = created + transit (models.py, Ragib) and recommend.eta_tick = T + transit (Saif's RS-04); new-shipment impact unchanged (both off-by-ones cancelled)
2026-09-29 · RS-05 · detect.py: demand_spike by residual z-score (last 4 rows vs normal w/o events, relative to station's own 24-row level, σ from uniform noise incl. reference error, z>5) + sim multiplier + info alert for announced future spikes; supply_delay also when planned_tick moves (first_seen_supply '<id>@tick'); status alerts show 'until tick N', CONSTRAINED shows 50% policy · spike fixture: alert at tick 101 (start 100) for dhaka only, resolved after; 0 false alarms (noise max z 3.97) (docs/results/detection.md) · evaluate.snapshot_at(fixture, tick) rebuilds any tick
2026-09-29 · RS-06 · (done by Saif) intel/optimize.py: one GLOP LP per tick (x per route option, shortfall + refill-gap vars weighted by p_stockout, per-depot dispatch/stock and per-station headroom rows, route-order tie-break costs), 2 s limit, one route per pair, floored to 100 L; plan() picks PLANNER (default greedy) and falls back to greedy on any LP problem (fallback_activations_total{optimizer}); pipeline imports plan from optimize. scripts/benchmark.py: 3 scenarios × 2 planners, 192 ticks each, real pipeline in auto mode, self-check on the end tick → docs/results/optimizer.md: equal on baseline/crisis, greedy 94.0% vs LP 93.1% under stress → greedy default. Replay tests for LP: 331/329 recs, 0 rule violations · Also: pending recs now stay ≥8 ticks and ≥60 s after the planner last proposed them (cards blinked at sim speed; risk back to ok still drops them at once)
2026-09-29 · RS-07 · (done by Saif) intel/residual.py: EWMA of the baseline's relative error per (station, fuel, hour of day), shrunk n/(n+k), significance-gated vs the sim noise, capped ±50%; stateless refit each tick; params versioned in backend/models/residual.json (residual-1, α=0.3 k=1 z=2) by scripts/train_residual.py; forecast() = baseline + residual, any problem → baseline_forecast + fallback{forecast_model}; Forecast.model = version, station page model.version/mae, Prometheus forecast_model_info{version}. docs/results/forecast.md: +0.4% MAE on the published world (noise floor), −35% on a reshaped day (16.9 → 11.0 L/row). Dockerfile copies models/
