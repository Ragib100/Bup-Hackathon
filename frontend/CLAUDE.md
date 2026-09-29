# frontend/

React 18 + Vite + TypeScript (strict) + TanStack Query + Tailwind + Recharts. pnpm.
Talks only to backend `/api/*` (never to the simulator directly).

```
src/
  api/        client.ts (fetch wrapper, credentials:'include'), hooks per resource
  pages/      Overview, Station, Recommendations, Decisions, Health, Chaos(admin)
  components/ small, presentational; no fetch inside components
  lib/        format (liters, ticks→hours), types.ts (mirror backend schemas)
```

Rules
- Live updates come from backend SSE `/api/stream`, which invalidates TanStack queries. Do not poll faster than 5s.
- Always render loading, error, stale, and degraded states. Banner if backend reports `degraded` or `stale`.
- Every figure is labeled "Simulated". Units are shown (L, h).
- No secrets in the frontend, no tokens in localStorage (cookie auth only). No `dangerouslySetInnerHTML`.
- Approve/Reject buttons are shown only for the operator role; the backend enforces it anyway.
- Keep it clean: one accent color, status colors green/amber/red, no heavy UI kits.
