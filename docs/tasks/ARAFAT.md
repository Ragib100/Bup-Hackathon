# Arafat · Operator frontend
Owns: `frontend/**`
Start a task: open Claude in the repo folder and type **`I am Arafat. Do AR-01.`**
Total: 7 tasks · 10 sessions. `[ ]` = todo, `[~]` = in progress, `[x]` = merged to main.
Until the backend is live (RG-05), build against **mocks** that match `docs/CONTRACTS.md` exactly.

---
### AR-01 · Frontend skeleton + mocks `[x]`
Sessions 2 · Wave 1 · Depends: none · Unblocks: AR-02..05, SA-02
- **Starting point:** skeleton exists (package.json with ALL deps, Next.js App Router, Tailwind, `lib/types.ts`, `api/hooks.ts`, Layout, Dockerfile). Pages are stubs in `src/app/**/page.tsx`. Run `pnpm install && pnpm dev`. The backend MVP exists, so mocks are optional.
- pnpm + Next.js 16 (App Router) + React 19 + TS strict + Tailwind + TanStack Query + Recharts + ESLint.
- `src/lib/types.ts` = CONTRACTS §2. `src/api/client.ts` fetch wrapper (credentials include, typed errors). `src/mocks/` realistic JSON for every endpoint; `NEXT_PUBLIC_USE_MOCKS=true` switches the source.
- Layout: sidebar (Overview, Alerts, Recommendations, Decisions, Health, Chaos), top bar with tick, sim time, "SIMULATED" badge, and health dot.
- `frontend/Dockerfile`: build stage, then Next standalone server as non-root `node`. `next.config.ts` rewrites `/api` → `backend:8080` (compression off for SSE).
- Done when: `pnpm dev` shows the layout with mock data, and `pnpm lint && pnpm build` pass.

### AR-02 · Overview page `[x]`
Sessions 2 · Wave 2 · Depends: AR-01
- 2 depot cards + 4 station cards grouped by region. Per fuel: inventory bar (% of capacity, color by risk level), hours-to-stockout. Status badges (OPEN/OUTAGE/CONSTRAINED).
- Routes list (AVAILABLE/DISRUPTED, transit, max). Incoming supply timeline (next arrivals, DELAYED highlighted). In-transit shipments. KPI row: service level, unmet L, active alerts, pending recommendations.
- Done when: it looks clean at laptop width and fits the demo screen without scrolling the KPI row.

### AR-03 · Alerts + station detail `[x]`
Sessions 1 · Wave 2 · Depends: AR-01
- Alerts list (severity color, filter by type, active/resolved). Summary panel on top from `GET /api/incidents/summary` (text + LLM/template tag; hide if there are no active alerts).
- Station page: fuel tabs; chart with actual demand, forecast mean, and band; projected inventory line with a stockout marker; related alerts.
- Done when: both pages render the mock data correctly.

### AR-04 · Recommendations page `[x]`
Sessions 2 · Wave 2 · Depends: AR-01
- Card per recommendation, matching the brief's example: station/fuel, reason, current inv, expected demand, qty + route, risk before → after, confidence bar ("Needs review" if < 0.6), signals, constraints, alternatives (expandable), explanation text with an LLM/template tag, engine tag.
- Approve / Reject (with a reason) buttons, confirm dialog, optimistic disable to prevent double submit. Approve sends `{updated_tick}` of the card the operator saw. On 409 `REC_CHANGED`: refetch and show "Recommendation changed, please review again". If the returned `Decision` has an `error_code` (the sim rejected it), show it on the card; it is not an API error.
- Done when: the mock approve flow works, and the buttons are hidden for the viewer role (mock `Me`).

### AR-05 · Decisions history `[x]`
Sessions 1 · Wave 3 · Depends: AR-01 (build on mocks; real lifecycle data arrives with RG-06)
- Table: time, actor, mode, action, station/fuel/qty, allocation status chip, error code. Row expands to a lifecycle timeline (PENDING → IN_TRANSIT → ARRIVED/FAILED). Cancel button when PENDING (operator).
- Done when: it renders from mocks, and the cancel button follows the role and status rules.

### AR-06 · Go live: real API + SSE + health `[x]`
Sessions 1 · Wave 3 · Depends: RG-05
- Turn mocks off by default. `/api/stream` EventSource invalidates queries (reconnect with backoff). Health page (CONTRACTS `Health`): component table, p95, error rate, breaker, stale.
- Global banners: amber "Data may be stale", red "Degraded mode: showing last known state".
- Done when: the UI updates every tick with the real backend, and stopping the sim shows the degraded banner.

### AR-07 · Login, roles, chaos panel `[x]`
Sessions 1 · Wave 4 · Depends: SA-03, SA-06
- **Backend ready (SA-03):** real login works now (`admin` / `ADMIN_PASSWORD` from `.env`, more users: `make user-add U=name ROLE=operator`). When this task ships, set `AUTH_READS=true` in `.env.example` so every page needs a login.
- Login page, `Me` context, logout. Route guard. Role-based buttons.
- Chaos page (admin): one-click buttons for the demo crisis script (PLAN.md), a fault form, "Clear faults", manual/auto mode toggle.
- Done when: viewer/operator/admin each see the correct UI, and the chaos buttons trigger real events.

---
## Log (newest last: date · task · what changed · notes for next task)
2026-09-29 · AR-01 · types.ts synced to CONTRACTS (updated_tick, IncidentSummary, sim_invalid_response, error codes); typed mock backend in src/mocks (all endpoints, roles, REC_CHANGED/NOT_PENDING/CANNOT_CANCEL); hooks per endpoint (useApprove sends updated_tick); top bar tick/sim time/status/health; ESLint; Dockerfile --frozen-lockfile · `pnpm dev`=mocks, `pnpm dev:live`=real backend; VITE_MOCK_ROLE=viewer to test hidden buttons; pnpm via `npx pnpm@10` if not installed (Node 25 has no corepack)
2026-09-29 · AR-01 · switched Vite → Next.js 16 App Router (React 19): pages now in src/app/(main)/**/page.tsx, /api proxied via next.config.ts rewrites (BACKEND_URL), Docker = standalone node server non-root; env vars now NEXT_PUBLIC_USE_MOCKS / NEXT_PUBLIC_MOCK_ROLE · every page needs "use client"; use next/link + usePathname/useParams, not react-router
2026-09-29 · AR-02 · Overview page: KPI row, depot/station cards grouped by region (inventory bars colored by risk, hours-to-stockout, status badges), routes, incoming supply timeline (DELAYED highlighted), in-transit list; shared components/ui.tsx (Card, StatusBadge, InventoryBar, Kpi, QueryState) · reuse ui.tsx in AR-03..05; everything is derived from /api/state, no hard-coded ids; station cards link to /stations/[id]
2026-09-29 · AR-03 · Alerts page (incident summary w/ LLM/TEMPLATE tag hidden when no active alerts, active/resolved switch, type filter) + station page (fuel tabs, demand vs forecast band chart, projected inventory with stockout marker, facts, related alerts); shared components/AlertList.tsx, SourceTag in ui.tsx; fuelsOf/title/regionName/compact moved to lib/format.ts · useStationForecast now takes fuel|undefined (enabled guard); Recharts colors must be hex, not CSS vars
2026-09-29 · AR-04 · Recommendations page: pending/history tabs, cards (brief headline facts, risk before→after, confidence bar + NEEDS REVIEW <0.6, why + LLM/TEMPLATE tag, signals, constraints, expandable alternatives, LP/GREEDY tag); approve/reject via components/ConfirmDialog.tsx (reject needs reason); buttons disabled while pending; REC_CHANGED/NOT_PENDING shown on card; decided cards stay with outcome banner (sim error_code shown) · useWrite now returns typed results; buttons hidden unless role operator/admin
2026-09-29 · AR-05 · Decisions page: audit table (time, actor, mode, action, station·fuel·qty, allocation chip, error), row expands to lifecycle timeline PENDING→IN_TRANSIT→ARRIVED/FAILED/CANCELLED + audit fields; Cancel (operator/admin, PENDING only) with confirm + CANNOT_CANCEL message · station/fuel/qty come from in_transit allocation or the linked recommendation (Decision has no such fields); CANNOT_CANCEL added to CONTRACTS error list + types.ts
2026-09-29 · AR-06 · `pnpm dev` = real backend, `pnpm dev:mock` = mocks; SSE /api/stream refetch throttled to 1/s, reconnect backoff 1→30s, live/reconnecting badge; banners (backend unreachable, degraded + sim detail, stale); Health page (overall, p95, error rate, tick, breaker, stale, 5-component table); NO_DATA/404 shown as "waiting" not errors · NOT yet verified against the real backend (degraded banner when sim stops) → finish that, then mark [x]
2026-09-29 · AR-07 · login page (safe ?next= redirect, 401/429/network messages), route guard in Layout + global 401 → re-check /auth/me, logout, lib/roles.ts hasRole (nav hides Chaos for non-admins), Chaos page (mode toggle w/ confirm, 5 demo-script buttons from PLAN.md picking ids from the live world, custom event + fault forms, clear faults, activity log); .env.example AUTH_READS=true · blocked: /api/chaos/* needs SA-06 (Saif); buttons show "chaos API not available (SA-06)" until then
2026-09-29 · AR-06 · (finished by Saif) verified against the real backend in docker via :3000: sim stopped → /api/state degraded=true, health degraded + breaker open + simulator down (ConnectError) → red banner; sim back → recovers on its own; stale_data fault → stale=true → amber banner; all pages 200 · nothing changed in code
2026-09-29 · AR-07 · (finished by Saif) chaos page now works with SA-06 (its params match the backend's per-type whitelist); added "Active now" card (GET /api/chaos/status: active faults + scheduled/active events with tick countdown), useChaosStatus hook + mock · With AUTH_READS=true in .env every page needs a login; existing .env files may still say false
