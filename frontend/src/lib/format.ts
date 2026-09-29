export const liters = (v: number) => `${Math.round(v).toLocaleString()} L`;
export const pct = (v: number) => `${Math.round(v * 100)}%`;
export const hours = (v: number | null | undefined) => (v == null ? "–" : `${v.toFixed(1)} h`);
export const levelColor = { ok: "bg-ok", watch: "bg-watch", critical: "bg-critical" } as const;
