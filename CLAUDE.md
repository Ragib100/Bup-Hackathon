# FuelOps: BUP CSE Fest 2026 Hackathon

Fuel-supply decision-support platform on top of the organizer's BUP Fuel Supply Simulator (it is the world, we are the brain).
Team: **Saif, Ragib, Rashed, Arafat**. All are beginners, so explain simply.

## Token rules (read first)
- NEVER open `main docs/*` (huge scanned files). Use the condensed docs instead:
  - `docs/tasks/<NAME>.md`: that member's numbered tasks + log (**the only place with checkboxes**)
  - `docs/CONTRACTS.md`: API/type contracts between members
  - `docs/SIMULATOR.md`: simulator API + world data
  - `docs/ARCHITECTURE.md`: design, resilience matrix, metrics, security
  - `docs/BRIEF.md`: requirements + scoring (read only for planning/demo)
  - `docs/PLAN.md`: waves + team tasks · `docs/SETUP.md`: install/git guide · `docs/DECISIONS.md`: stack log
- Read only what the task's bullets need. Each code folder has its own `CLAUDE.md`; follow it there.
- Use Grep and targeted reads. No repo-wide sweeps. Replies stay short. Don't restate plans or unchanged code.

## Task protocol (member says "I am <Name>. Do <ID>.")
If the name or ID is missing, ask for it once.
**Start**
1. `git pull` (stay on `main`, no feature branches, time is short). Read ONLY that task's section in `docs/tasks/<NAME>.md` + the last 3 Log lines.
2. Check that every "Depends" task is `[x]` in its owner's file. If one isn't: stop, and say who they are waiting for and which unblocked task they can do instead.
3. Mark the task `[~]`.

**Work**
4. Stay inside the member's "Owns" paths. If another area must change, keep it minimal and name it in the handoff.
5. Match `docs/CONTRACTS.md` exactly. If a contract must change, edit it and flag it in the handoff.
6. Run tests/lint for what you touched. Fix until green.

**Finish**
7. Mark `[x]`. Append one Log line: `YYYY-MM-DD · ID · what changed · gotchas for next task`.
8. `git pull --rebase`, then commit on `main` (conventional message, e.g. `feat(sim): resilient client (RG-02)`), then `git push`. **Never add a `Co-Authored-By: Claude` line (or any Claude/AI attribution) to commits.** If the push fails (auth), tell the user to run `git push`.
9. End the reply with the handoff below.

## Handoff format (mandatory: end of EVERY task, and any reply where the user must act)
Always finish with a short **⚠️ Action required** block, even if the answer is "nothing".
```
✅ <ID> done: <one line of what now works>

⚠️ Action required
1. <what to do>: `<exact command>` → you should see: <result>
2. ...
(or: "None, all done and pushed.")

⏭️ Next: <ID> <title> (or: blocked by <ID>, owner <name>)
```
Rules: max ~5 numbered steps, one action each, copy-paste commands, plain words (explain jargon once).
Only real human-only actions: `git push` when auth fails, sudo installs, secrets/API keys in `.env`, GitHub/account settings,
checking something in the browser, telling a teammate they're unblocked, and anything that failed (with the exact error).

## No-conflict file ownership
- Every file already exists. Owners: see "Owns" at the top of each `docs/tasks/<NAME>.md`. Edit only your own files.
- Shared files are pre-filled on purpose, so nobody needs to touch them: `backend/pyproject.toml` (all deps), `frontend/package.json` (all deps), `backend/app/main.py` (all routers wired), `infra/docker-compose.yml`. If a change is truly needed, make it in its own tiny commit and tell the group.
- Stubs are marked `TODO <task-id> (<owner>)`.
- Lockfiles: `backend/uv.lock` is created in RG-01 and `frontend/pnpm-lock.yaml` in AR-01. Nobody else adds deps. On a lockfile merge conflict, take main's version and re-run `uv lock` / `pnpm install`.
- `docs/CONTRACTS.md` is shared: change it only together with the code on both sides, and say so in the handoff.

## Stack
Python 3.12 · uv · FastAPI · Pydantic v2 · SQLAlchemy 2 async + Alembic · PostgreSQL 17 · httpx (hand-rolled retry + breaker) · OR-Tools
Next.js 16 (App Router) + React 19 + TS · TanStack Query · Tailwind v4 · Recharts · pnpm
Docker Compose · Prometheus · Grafana · structlog · k6 · GitHub Actions
LLM: Claude API `claude-haiku-4-5-20251001`, template fallback always.

## Hard rules
1. Never modify the simulator. Domain writes go only through `POST /v1/allocations` and `/cancel`. `/admin/*` is used only in tests, scripts, and the admin chaos panel, never in the decision path.
2. REST is truth; SSE is only a hint to re-GET.
3. Every simulator call goes through `backend/app/sim/client.py`.
4. Every recommendation has: reason, signals, constraints, impact, confidence, alternatives. It is saved to the audit log.
5. Every intelligent part has a fallback (LP→greedy, model→baseline, LLM→template). Fallbacks are counted in metrics.
6. Security: secrets only in `.env` (never commit; keep `.env.example` updated). Pydantic validates all input. Approve/cancel needs `operator`; chaos needs `admin`. Containers run non-root with pinned image tags.
7. New dependency → add one line to `docs/DECISIONS.md`.
8. Everyone commits straight to `main` (no branches/PRs, time is short). Always `git pull --rebase` before committing and push right after, so conflicts stay tiny. Only touch your own files.
9. **The judges' simulator must work with our project, not just our local one.** Judges run the published image and may use another seed, scenario, speed, preloaded events, or a start in RUNNING mode.
   - The sim URL comes only from `SIM_BASE_URL` (never hard-coded).
   - Read the world (ids, fuels, routes, capacities) from the API every time. Never hard-code entity ids or quantities in logic. The profile tables in `docs/SIMULATOR.md` are only a forecast prior, with a data-driven fallback.
   - Parse leniently: unknown fields are ignored, and timestamps may or may not have a timezone. Handle the tick going backwards (a reset) and events that already exist at start.
   - Never call `/admin/*` in the decision path, and don't rely on the sim being PAUSED.
   - Before every merge touching `backend/app/sim/`, run `make check-sim` (add `SIM=<url>` to test against a different simulator). It must pass.

## Commands
`make up` · `make down` · `make logs` · `make sim-run` / `sim-pause` / `sim-reset` · `make test` · `make lint`
Backend: `cd backend && uv run pytest -q` · Frontend: `cd frontend && pnpm dev`
URLs: app :3000 · backend :8080/docs · grafana :3001 · sim :8000/docs, :8000/admin
