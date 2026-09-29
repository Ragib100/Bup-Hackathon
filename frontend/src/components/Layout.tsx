"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { USE_MOCKS } from "../api/client";
import { useAppState, useHealth, useLiveUpdates, useMe } from "../api/hooks";
import { simTime } from "../lib/format";

const NAV = [
  ["/", "Overview"], ["/alerts", "Alerts"], ["/recommendations", "Recommendations"],
  ["/decisions", "Decisions"], ["/health", "Health"], ["/chaos", "Chaos"],
] as const;

const DOT = { ok: "bg-ok", degraded: "bg-watch", down: "bg-critical" } as const;

export default function Layout({ children }: { children: React.ReactNode }) {
  const pathname = usePathname() ?? "/";
  useLiveUpdates();
  const health = useHealth();
  const state = useAppState();
  const me = useMe();
  // No answer from /api/health at all means the backend itself is down.
  const status = health.isError ? "down" : health.data?.status;
  const tick = state.data?.tick ?? health.data?.sim_tick;

  return (
    <div className="flex min-h-screen">
      <aside className="w-52 shrink-0 border-r border-slate-200 bg-white p-4">
        <div className="mb-6 text-lg font-semibold">
          Fuel<span className="text-accent">Ops</span>
        </div>
        <nav className="flex flex-col gap-1">
          {NAV.map(([to, label]) => {
            const isActive = to === "/" ? pathname === "/" : pathname.startsWith(to);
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
            {me.data && <span className="text-xs">{me.data.username} · {me.data.role}</span>}
            <span className="flex items-center gap-1.5" title={`System ${status ?? "loading"}`}>
              <span className={`h-2.5 w-2.5 rounded-full ${status ? DOT[status] : "bg-slate-300"}`} />
              <span className="text-xs">{status ?? "…"}</span>
            </span>
          </div>
        </header>
        <main className="p-6">{children}</main>
      </div>
    </div>
  );
}
