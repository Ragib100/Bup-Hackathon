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

/** Known fuels first, then any extra fuel the simulator sends. */
export const fuelsOf = (capacity: Record<string, number>): string[] => {
  const known = ["DIESEL", "PETROL", "OCTANE"];
  return [...known.filter((f) => f in capacity), ...Object.keys(capacity).filter((f) => !known.includes(f))];
};
/** "DIESEL" → "Diesel", "stockout_risk" → "Stockout risk". */
export const title = (s: string) => (s.charAt(0).toUpperCase() + s.slice(1).toLowerCase()).replace(/_/g, " ");
/** "region-dhaka" → "Dhaka". */
export const regionName = (id: string) =>
  id.replace(/^region[-_]/i, "").replace(/[-_]/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
/** Chart axis: 12500 → "12.5k". */
export const compact = (v: number) => (Math.abs(v) >= 1000 ? `${+(v / 1000).toFixed(1)}k` : `${Math.round(v)}`);
