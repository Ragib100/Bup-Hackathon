// Modal confirm dialog. With `reasonLabel` it asks for a required free-text reason (e.g. reject).
import { useEffect, useRef, useState } from "react";

export function ConfirmDialog({ title, children, confirmLabel, tone = "accent", reasonLabel, onConfirm, onClose }: {
  title: string; children?: React.ReactNode; confirmLabel: string; tone?: "accent" | "critical";
  reasonLabel?: string; onConfirm: (reason: string) => void; onClose: () => void;
}) {
  const [reason, setReason] = useState("");
  const first = useRef<HTMLTextAreaElement & HTMLButtonElement>(null);
  const needsReason = Boolean(reasonLabel);
  const ok = !needsReason || reason.trim().length > 0;

  useEffect(() => {
    first.current?.focus();
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4" onClick={onClose}>
      <div role="dialog" aria-modal="true" aria-label={title} onClick={(e) => e.stopPropagation()}
        className="w-full max-w-md rounded-lg bg-white p-5 shadow-xl">
        <h2 className="text-base font-semibold">{title}</h2>
        {children && <div className="mt-2 text-sm text-slate-600">{children}</div>}
        {needsReason && (
          <label className="mt-4 block text-sm">
            <span className="text-slate-700">{reasonLabel}</span>
            <textarea ref={first} value={reason} onChange={(e) => setReason(e.target.value)} rows={3} maxLength={500}
              className="mt-1 w-full rounded border border-slate-300 p-2 text-sm focus:border-accent focus:outline-none" />
          </label>
        )}
        <div className="mt-5 flex justify-end gap-2">
          <button onClick={onClose} className="rounded px-3 py-1.5 text-sm text-slate-600 hover:bg-slate-100">Cancel</button>
          <button ref={needsReason ? undefined : first} disabled={!ok} onClick={() => onConfirm(reason.trim())}
            className={`rounded px-3 py-1.5 text-sm font-medium text-white disabled:opacity-40 ${tone === "critical" ? "bg-critical hover:bg-critical/90" : "bg-accent hover:bg-accent/90"}`}>
            {confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}
