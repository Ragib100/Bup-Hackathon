export const liters = (v: number) => `${Math.round(v).toLocaleString()} L`;
export const pct = (v: number) => `${Math.round(v * 100)}%`;
export const hours = (v: number | null | undefined) => (v == null ? "–" : `${v.toFixed(1)} h`);
export const levelColor = { ok: "bg-ok", watch: "bg-watch", critical: "bg-critical" } as const;

/** Sim time as "Day 1 · 10:30". Timestamps may come with or without a timezone; both are UTC. */
export function simTime(iso: string | undefined, start = "2026-01-01T00:00:00Z"): string {
  if (!iso) return "–";
  const t = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`);
  if (Number.isNaN(t.getTime())) return iso;
  const day = Math.floor((t.getTime() - new Date(start).getTime()) / 86_400_000) + 1;
  const hh = String(t.getUTCHours()).padStart(2, "0");
  const mm = String(t.getUTCMinutes()).padStart(2, "0");
  return `Day ${day} · ${hh}:${mm}`;
}
