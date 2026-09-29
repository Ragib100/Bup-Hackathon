# Risk engine results (RS-03)

Code: `backend/app/intel/risk.py`. Reproduce: `cd backend && uv run pytest tests/test_intel_risk.py -s`.

## Early warning on the baseline scenario
`tests/fixtures/baseline.json` runs 2 sim days with **no allocations**, so every station×fuel eventually runs dry.
Each recorded state (every 4 ticks) is replayed through `forecast()` + `assess_risk()`.

| station | fuel | first critical | first unmet demand | warning lead |
|---|---|---|---|---|
| tongi | DIESEL | t36 | t65 | 7.25 h |
| karnaphuli | DIESEL | t44 | t74 | 7.5 h |
| karnaphuli | OCTANE | t48 | t76 | 7.0 h |
| karnaphuli | PETROL | t52 | t79 | 6.75 h |
| coxsbazar | PETROL | t52 | t82 | 7.5 h |
| mirpur | PETROL | t52 | t83 | 7.75 h |
| mirpur | OCTANE | t60 | t87 | 6.75 h |
| coxsbazar | DIESEL | t60 | t91 | 7.75 h |
| coxsbazar | OCTANE | t80 | t108 | 7.0 h |
| mirpur | DIESEL | t80 | t111 | 7.75 h |
| tongi | PETROL | t104 | t133 | 7.25 h |
| tongi | OCTANE | t120 | t149 | 7.25 h |

- **Every** pair goes critical 6.75–7.75 h before it runs dry. The longest route takes 4 ticks (1 h) plus one tick to
  depart, so there is ~6 h of slack to act.
- **0 false alarms**: none of the 391 critical readings came without a real stockout within the 8 h horizon.
- "watch" fires earlier still (e.g. tongi DIESEL at t20).

## How it works
| rule | why |
|---|---|
| projection: stock − forecast row + arrivals, never below 0 | the sim serves min(demand, stock); the shortfall is reported as `unmet` liters |
| arrival tick A lands after row A (fuel visible from tick A+1); PENDING departs on its created tick | measured: `sim-probes.md` probe A (created t0 → IN_TRANSIT dep t0 → arrival t2 → in stock at t3) |
| PENDING shipments use `created + 1 + transit` | PENDING has no `expected_arrival_tick` |
| outage: no demand only inside the `station_outage` event window | sales resume at `end_tick + 1`; OUTAGE with no visible event → whole horizon |
| p_stockout = max over the horizon of Φ(−stock / σ_cum) | σ from the forecast (uniform noise n/√3, summed) |
| critical: p ≥ 0.6 or empty within 3 h · watch: p ≥ 0.2 or under 20 % of capacity | brief levels |

## Depot risk (`assess_depot_risk`)
Per depot×fuel over the next 24 h: inventory, supply due (SCHEDULED + DELAYED, with DELAYED reported separately), what
its stations will need shipped (forecast − stock − inbound; each station is assigned to the depot in its own region),
`cover = (inventory + supply) / need` (critical < 1, watch < 1.5), and `overflow`: liters the next arrival pushes above
capacity, which the sim throws away (data-notes §4). Not wired into the pipeline yet: RS-05 detection and RS-06
optimizer are the consumers.
