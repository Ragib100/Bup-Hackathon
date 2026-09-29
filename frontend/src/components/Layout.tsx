"use client";
import { useEffect } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { ApiError, USE_MOCKS } from "../api/client";
import { useAppState, useHealth, useLiveUpdates, useLogout, useMe, type LiveStatus } from "../api/hooks";
import { simTime } from "../lib/format";
import { hasRole } from "../lib/roles";
import type { Role } from "../lib/types";

const NAV: [string, string, Role][] = [
  ["/", "Overview", "viewer"], ["/alerts", "Alerts", "viewer"], ["/recommendations", "Recommendations", "viewer"],
  ["/decisions", "Decisions", "viewer"], ["/health", "Health", "viewer"], ["/chaos", "Chaos", "admin"],
];

const DOT = { ok: "bg-ok", degraded: "bg-watch", down: "bg-critical" } as const;

export default function Layout({ children }: { children: React.ReactNode }) {
  const pathname = usePathname() ?? "/";
  const router = useRouter();
  const live = useLiveUpdates();
  const health = useHealth();
  const state = useAppState();
  const me = useMe();
  const logout = useLogout();
  const loggedOut = me.error instanceof ApiError && me.error.status === 401;

  // Route guard: no session → login page, then come back here.
  useEffect(() => {
    if (loggedOut) router.replace(`/login?next=${encodeURIComponent(pathname)}`);
  }, [loggedOut, pathname, router]);

  // No answer from /api/health at all means the backend itself is down.
  const status = health.isError ? "down" : health.data?.status;
  const tick = state.data?.tick ?? health.data?.sim_tick;

  if (me.isPending || loggedOut) return <div className="p-6 text-sm text-slate-500">Loading…</div>;

  return (
    <div className="flex min-h-screen">
      <aside className="w-52 shrink-0 border-r border-slate-200 bg-white p-4">
        <div className="mb-6 text-lg font-semibold">
          Fuel<span className="text-accent">Ops</span>
        </div>
        <nav className="flex flex-col gap-1">
          {/* Backend down → /auth/me failed too; still show the read-only pages. */}
          {NAV.filter(([, , role]) => hasRole(me.data ?? { username: "", role: "viewer" }, role)).map(([to, label]) => {
            const isActive = to === "/" ? pathname === "/" || pathname.startsWith("/stations") : pathname.startsWith(to);
            return (
              <Link key={to} href={to}
                className={`rounded px-3 py-2 text-sm ${isActive ? "bg-slate-100 font-medium text-accent" : "hover:bg-slate-50"}`}>
                {label}
              </Link>
            );
          })}
        </nav>
      </aside>

      <div className="min-w-0 flex-1">
        <header className="flex items-center justify-between gap-4 border-b border-slate-200 bg-white px-6 py-3 text-sm">
          <div className="flex items-center gap-2">
            <span className="rounded bg-slate-100 px-2 py-0.5 text-xs font-medium tracking-wide text-slate-700"
              title="All data comes from the BUP Fuel Supply Simulator. No real fuel infrastructure is involved.">
              SIMULATED
            </span>
            {USE_MOCKS && (
              <span className="rounded bg-watch/15 px-2 py-0.5 text-xs font-medium tracking-wide text-watch"
                title="NEXT_PUBLIC_USE_MOCKS=true: data comes from src/mocks, not the backend">
                MOCK DATA
              </span>
            )}
          </div>

          <div className="flex items-center gap-5 text-slate-600">
            <span>tick <b className="font-mono text-slate-900">{tick ?? "–"}</b></span>
            <span className="font-mono text-slate-900">{simTime(state.data?.sim_time)}</span>
            {state.data?.sim_status && <span className="text-xs uppercase tracking-wide">{state.data.sim_status}</span>}
            <LiveBadge live={live} />
            <span className="flex items-center gap-1.5" title={`System ${status ?? "loading"}`}>
              <span className={`h-2.5 w-2.5 rounded-full ${status ? DOT[status] : "bg-slate-300"}`} />
              <span className="text-xs">{status ?? "…"}</span>
            </span>
            {me.data && (
              <span className="flex items-center gap-2 border-l border-slate-200 pl-4 text-xs">
                <span>{me.data.username} · <b className="font-medium">{me.data.role}</b></span>
                <button onClick={() => logout.mutate()} disabled={logout.isPending}
                  className="rounded border border-slate-300 px-2 py-0.5 hover:bg-slate-50">Log out</button>
              </span>
            )}
          </div>
        </header>
        <Banners health={health} state={state} />
        <main className="p-6">{children}</main>
      </div>
    </div>
  );
}

function LiveBadge({ live }: { live: LiveStatus }) {
  if (live === "mock") return null;
  return live === "live"
    ? <span className="text-xs text-ok" title="Receiving live updates from the backend (SSE)">● live</span>
    : <span className="text-xs text-watch" title="Live stream lost; reconnecting. Pages still refresh every 5s.">○ reconnecting…</span>;
}

/** Global warnings: backend unreachable / degraded (red) and stale (amber). */
function Banners({ health, state }: { health: ReturnType<typeof useHealth>; state: ReturnType<typeof useAppState> }) {
  const backendDown = health.isError && !(health.error instanceof ApiError && health.error.status > 0 && health.error.status < 500);
  const degraded = state.data?.degraded;
  const stale = state.data?.stale || health.data?.stale;
  const simDetail = health.data?.components.simulator.detail;

  if (backendDown) {
    return <Banner tone="critical">Backend unreachable. Showing the last data this page loaded; retrying automatically.</Banner>;
  }
  if (degraded) {
    return (
      <Banner tone="critical">
        Degraded mode: showing last known state{simDetail ? ` (${simDetail})` : ""}. Decisions may be paused until the simulator recovers.
      </Banner>
    );
  }
  if (stale) return <Banner tone="watch">Data may be stale: the simulator reports stale data, so auto-submit is paused.</Banner>;
  return null;
}

function Banner({ tone, children }: { tone: "critical" | "watch"; children: React.ReactNode }) {
  return (
    <div role="alert" className={`border-b px-6 py-2 text-sm font-medium ${tone === "critical"
      ? "border-critical/30 bg-critical/10 text-critical" : "border-watch/30 bg-watch/10 text-watch"}`}>
      {children}
    </div>
  );
}
