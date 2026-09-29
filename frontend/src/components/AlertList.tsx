// Alert rows, used by the Alerts page and the station page. Presentational only.
import Link from "next/link";
import { title } from "../lib/format";
import type { Alert, Severity } from "../lib/types";

const SEV: Record<Severity, { bar: string; chip: string }> = {
  critical: { bar: "bg-critical", chip: "bg-critical/15 text-critical" },
  warning: { bar: "bg-watch", chip: "bg-watch/15 text-watch" },
  info: { bar: "bg-slate-300", chip: "bg-slate-100 text-slate-600" },
};

export function AlertList({ alerts, name, empty = "No alerts." }: {
  alerts: Alert[]; name: (id: string) => string; empty?: string;
}) {
  if (alerts.length === 0) return <p className="text-sm text-slate-500">{empty}</p>;
  return (
    <ul className="divide-y divide-slate-100">
      {alerts.map((a) => {
        const sev = SEV[a.severity] ?? SEV.info;
        return (
          <li key={a.id} className={`flex gap-3 py-2.5 ${a.resolved_at ? "opacity-60" : ""}`}>
            <span className={`w-1 shrink-0 rounded-full ${sev.bar}`} />
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-2 text-xs">
                <span className={`rounded px-1.5 py-0.5 font-medium uppercase tracking-wide ${sev.chip}`}>{a.severity}</span>
                <span className="font-medium text-slate-700">{title(a.type)}</span>
                {a.station_id && (
                  <Link href={`/stations/${encodeURIComponent(a.station_id)}`} className="text-accent hover:underline">
                    {name(a.station_id)}
                  </Link>
                )}
                {a.depot_id && <span className="text-slate-500">{name(a.depot_id)}</span>}
                {a.fuel && <span className="text-slate-500">{title(a.fuel)}</span>}
                <span className="ml-auto text-slate-400">
                  tick {a.tick}{a.resolved_at && " · resolved"}
                </span>
              </div>
              <p className="mt-1 text-sm">{a.message}</p>
            </div>
          </li>
        );
      })}
    </ul>
  );
}
