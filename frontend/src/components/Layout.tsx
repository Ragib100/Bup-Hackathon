import { NavLink, Outlet } from "react-router-dom";
import { useHealth, useLiveUpdates } from "../api/hooks";

const NAV = [
  ["/", "Overview"], ["/alerts", "Alerts"], ["/recommendations", "Recommendations"],
  ["/decisions", "Decisions"], ["/health", "Health"], ["/chaos", "Chaos"],
] as const;

export default function Layout() {
  useLiveUpdates();
  const health = useHealth();
  const status = health.data?.status ?? "down";
  const dot = { ok: "bg-ok", degraded: "bg-watch", down: "bg-critical" }[status];
  return (
    <div className="flex min-h-screen">
      <aside className="w-52 shrink-0 border-r border-slate-200 bg-white p-4">
        <div className="mb-6 text-lg font-semibold">FuelOps</div>
        <nav className="flex flex-col gap-1">
          {NAV.map(([to, label]) => (
            <NavLink key={to} to={to} end={to === "/"}
              className={({ isActive }) => `rounded px-3 py-2 text-sm ${isActive ? "bg-slate-100 font-medium" : "hover:bg-slate-50"}`}>
              {label}
            </NavLink>
          ))}
        </nav>
      </aside>
      <div className="flex-1">
        <header className="flex items-center justify-between border-b border-slate-200 bg-white px-6 py-3 text-sm">
          <span className="rounded bg-slate-100 px-2 py-0.5 text-xs font-medium tracking-wide">SIMULATED</span>
          <span className="flex items-center gap-2">
            tick {health.data?.sim_tick ?? "–"}
            <span className={`h-2.5 w-2.5 rounded-full ${dot}`} title={status} />
          </span>
        </header>
        <main className="p-6"><Outlet /></main>
      </div>
    </div>
  );
}
