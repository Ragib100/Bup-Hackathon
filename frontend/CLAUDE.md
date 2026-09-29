# frontend/

React 18 + Vite + TypeScript (strict) + TanStack Query + Tailwind + Recharts + ESLint. pnpm.
`pnpm dev` = mock backend (`src/mocks`, `.env.development`; `VITE_MOCK_ROLE` sets the role) · `pnpm dev:live` = real backend on :8080 · `pnpm lint && pnpm build` before every commit.
Talks only to backend `/api/*` (never to the simulator directly).

```
src/
  api/        client.ts (fetch wrapper, credentials:'include'), hooks per resource
  pages/      Overview, Station, Recommendations, Decisions, Health, Chaos(admin)
  components/ small, presentational; no fetch inside components
  lib/        format (liters, ticks→hours, sim time), types.ts (= docs/CONTRACTS.md §2)
  mocks/      data.ts (typed fixtures, baseline world) + index.ts (in-memory backend with roles + error codes)
```

Rules
- Live updates come from backend SSE `/api/stream`, which invalidates TanStack queries. Do not poll faster than 5s.
- Always render loading, error, stale, and degraded states. Banner if backend reports `degraded` or `stale`.
- Every figure is labeled "Simulated". Units are shown (L, h).
- No secrets in the frontend, no tokens in localStorage (cookie auth only). No `dangerouslySetInnerHTML`.
- Approve/Reject buttons are shown only for the operator role; the backend enforces it anyway.
- Contract change → update `lib/types.ts` and `mocks/data.ts` together (the mocks are typed, so lint catches drift).
- Keep it clean: one accent color, status colors green/amber/red, no heavy UI kits.
