# Plan overview

Checkboxes live **only** in each member's file (`docs/tasks/<NAME>.md`). This page shows the order and the dependencies.

| Member | Area | File | Tasks · Sessions |
|---|---|---|---|
| Saif | DevOps, security, observability, GenAI explanations, load test | [SAIF.md](tasks/SAIF.md) | 7 · 10 |
| Ragib | Backend core & simulator integration | [RAGIB.md](tasks/RAGIB.md) | 7 · 10 |
| Rashed | AI / intelligence (forecast, risk, detection, optimizer) | [RASHED.md](tasks/RASHED.md) | 7 · 10 |
| Arafat | Operator frontend | [ARAFAT.md](tasks/ARAFAT.md) | 7 · 10 |

"Session" = one Claude conversation. Start a fresh one per task (type `/clear`).

## Waves (a task can start as soon as its "Depends" tasks are `[x]`)
| Wave | Saif | Ragib | Rashed | Arafat |
|---|---|---|---|---|
| 1 Foundation | SA-01 | RG-01 → RG-02 | RS-01 | AR-01 |
| 2 Core | SA-02, SA-03 | RG-03 → RG-04 → RG-05 | RS-02 → RS-03 → RS-04 | AR-02, AR-03, AR-04 |
| 3 Decide | SA-04, SA-05, SA-06 | RG-06 | RS-05, RS-06 | AR-05, AR-06 |
| 4 Harden | SA-07 | RG-07 | RS-07 | AR-07 |
| 5 Prove | TM-01..04 (whole team) | | | |

Critical path (do these fast): **RG-01 → RG-02 → RG-04 → RG-05 → RG-06**. RG-04 also needs **RG-03** (which needs SA-01's Postgres), and RG-06 also needs **RS-01 → RS-04** and **SA-03**. If Ragib is blocked, others help here.
Waiting on someone? Work on the next task that isn't blocked, or build against mocks/fixtures.

## Team tasks (Wave 5)
- [ ] **TM-01** README final + architecture diagram PNG (sim → backend → intel → decision → app → monitoring) + assumptions + config table · lead **Ragib** · 1 session
- [ ] **TM-02** Resilience evidence: record each failure in the ARCHITECTURE resilience matrix (screenshot + log line) → `docs/results/resilience.md` · lead **Saif** · 1 session
- [ ] **TM-03** Demo rehearsal ×2: the 14-step story (BRIEF.md) + crisis script below, timed, one speaker per part · lead **Arafat** · no Claude needed
- [ ] **TM-04** Final check: fresh clone on a different PC → `make up` works from zero · lead **Rashed** · 1 session

## Demo crisis script (also used for testing)
1. `demand_spike` region-dhaka ×1.8 at tick+4 for 24
2. `route_disruption` route-gazipur-mirpur, then show the reroute via route-patiya-mirpur
3. `shipment_delay` depot-patiya DIESEL 8 ticks
4. fault `error_rate 0.5` 60s, then `stream_disconnect` 60s, then show breaker, degraded mode, and recovery
