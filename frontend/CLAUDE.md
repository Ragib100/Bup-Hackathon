# frontend/

Next.js 16 App Router + React 19 + TypeScript (strict) + TanStack Query + Tailwind + Recharts + ESLint. pnpm.
`pnpm dev` = real backend on :8080 (`make dev-backend` first) · `pnpm dev:mock` = mock backend (`src/mocks`; `NEXT_PUBLIC_MOCK_ROLE` sets the role) · `pnpm lint && pnpm build` before every commit.
Auth: every page except /login needs a session (guard in `components/Layout.tsx`); roles via `lib/roles.ts` `hasRole()`.
Dev server on :5173. Talks only to backend `/api/*` (never to the simulator directly); `next.config.ts` proxies it (`BACKEND_URL`).

```
src/
  api/        client.ts (fetch wrapper, credentials:'include'), hooks per resource
  app/        routes: layout.tsx + providers.tsx (QueryClient); (main)/ = pages with sidebar:
              page.tsx (Overview), alerts, stations/[id], recommendations, decisions, health, chaos(admin); login/
  components/ small, presentational; no fetch inside components
  lib/        format (liters, ticks→hours, sim time), types.ts (= docs/CONTRACTS.md §2)
  mocks/      data.ts (typed fixtures, baseline world) + index.ts (in-memory backend with roles + error codes)
```

Rules
- Every page and data component starts with `"use client"` (data comes from TanStack Query in the browser, no server fetching). Navigation: `next/link` + `next/navigation`.
- Live updates come from backend SSE `/api/stream`, which invalidates TanStack queries. Do not poll faster than 5s.
- Always render loading, error, stale, and degraded states. Banner if backend reports `degraded` or `stale`.
- Every figure is labeled "Simulated". Units are shown (L, h).
- No secrets in the frontend, no tokens in localStorage (cookie auth only). No `dangerouslySetInnerHTML`.
- Approve/Reject buttons are shown only for the operator role; the backend enforces it anyway.
- Contract change → update `lib/types.ts` and `mocks/data.ts` together (the mocks are typed, so lint catches drift).
- Keep it clean: one accent color, status colors green/amber/red, no heavy UI kits.

<!-- BEGIN:nextjs-agent-rules -->

# This is NOT the Next.js you know

This version has breaking changes — APIs, conventions, and file structure may all differ from your training data. Read the relevant guide in `node_modules/next/dist/docs/` (resolved from this file's directory; in monorepos the `next` package may not be visible from the repo root) before writing any code. Heed deprecation notices.

This block is written and re-added by `next dev` — verify at `node_modules/next/dist/server/lib/generate-agent-files.js`. Removing it from a diff only re-creates the uncommitted change; committing it with your work keeps the tree clean.

<!-- END:nextjs-agent-rules -->
