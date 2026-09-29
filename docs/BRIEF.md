# Brief (condensed from official PDF)

**Goal:** operator-facing Fuel Supply Operations Platform on the BUP simulator that can observe, detect risk, predict shortage, recommend/simulate allocations, survive disruptions, and stay observable when parts fail.
Loop to demo: **Observe → Detect → Predict → Decide → Simulate → Act → Monitor → Recover.**
Judges want a working system they can interact with. Model accuracy alone is not the point.

## Must have
- Operator app (web). A notebook is not enough. Show a subset of: inventory, depot/station status, regional demand, shortage alerts, projected shortage risk, incoming supply, disruptions, recommended allocations, expected impact, system alerts, decision history, service health.
- Intelligence: ≥1 meaningful capability. Options: prediction (demand forecast, stockout probability, arrival/delay), detection (anomalous demand/inventory, bottlenecks, regional disruption), decision (optimization, heuristic, priority), GenAI (incident explanation, state summary, decision explanation). LLM must support ops, not just be a chatbot. RL is optional and, if used, must beat a heuristic baseline.
- Decision support: inspectable recommendations. Example: "Station X Diesel, stockout in 6.2h, inv 8,400 L, demand 11,900 L → 5,000 L from depot Y → risk 72%→19%". Show why, signals, constraints, impact, confidence, alternatives. Human stays in the loop.
- Crisis handling: shipment delay, demand spike, depot constraint, regional/route disruption, combined crisis. For each, show detection, evaluation, response, explanation, and recovery.
- Resilience policy: ML down→fallback policy; invalid sim response→reject + alert; low confidence→human review; backend dep down→retry/cached state/degraded mode. Use retries, timeouts, health checks, cache, validation, circuit breakers, rollback.
- DevOps: `docker compose up`. Source→Build→Test→Package→Deploy→Health check. CI/CD strongly encouraged.
- Observability: app (req rate, latency, errors, availability), system (CPU/mem), intelligence (prediction error, confidence, alert rate, decision freq, fallback activations), logs (actions, integration failures, decisions, recoveries). Tracing optional.
- Health page: Backend API, DB, Simulator, Prediction, Decision Engine + p95 latency + error rate.
- Load test ≥1 meaningful path. Report avg/p50/p95/p99 latency, throughput, error rate, concurrency, resource use, and explain the limits.
- Security hygiene: no hard-coded secrets, validate input, handle failures, document config, don't expose creds, restrict sensitive operator actions.
- Guardrails: sim only. Label results as simulated. Document assumptions. Human review for consequential decisions.

## Deliverables (required)
1 working app · 2 repo + setup docs · 3 sim integration · 4 intelligence · 5 operator UI · 6 architecture diagram (sim→data/backend→intelligence→decision→app→monitoring) · 7 reproducible deploy · 8 observability evidence · 9 resilience demo (≥1 failure) · 10 load-test evidence · 11 live demo.
**Recommended:** CI/CD, automated tests, experiment tracking, model versioning, decision audit history, deployment versioning, simulation replay, scenario config, automated fallback, rollback.

## Scoring
| Criterion | % |
|---|---|
| Working product & UX | 20 |
| Intelligence & decision quality | 20 |
| Architecture & integration | 15 |
| DevOps & engineering quality | 15 |
| Resilience & incident response | 10 |
| Observability & performance | 10 |
| Demo & problem understanding | 10 |

Organizers may inject surprise domain/engineering events during dev and judging. Complexity does not add score unless it contributes.

## Demo story (14 steps)
Normal ops → dashboard → demand rises → risk detected → shortage predicted → recommendation → operator inspects → allocation simulated → crisis event → system adapts → dependency failure injected → monitoring detects → fallback/recovery → ops continue.
