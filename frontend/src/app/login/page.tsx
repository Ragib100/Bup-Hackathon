"use client";
// Login (AR-07). The backend sets an httpOnly session cookie; nothing is stored in the browser by us.
import { Suspense, useEffect, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { ApiError, USE_MOCKS } from "../../api/client";
import { useLogin, useMe } from "../../api/hooks";

export default function LoginPage() {
  return <Suspense><LoginForm /></Suspense>;
}

/** Only same-site paths are allowed as a redirect target (no open redirect to another site). */
function safeNext(next: string | null) {
  return next && next.startsWith("/") && !next.startsWith("//") && !next.startsWith("/login") ? next : "/";
}

function LoginForm() {
  const router = useRouter();
  const next = safeNext(useSearchParams()?.get("next") ?? null);
  const me = useMe();
  const login = useLogin();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");

  // Already logged in (e.g. opened /login by hand): go straight on.
  useEffect(() => { if (me.data) router.replace(next); }, [me.data, next, router]);

  const error = login.error instanceof ApiError
    ? login.error.code === "RATE_LIMITED" ? `Too many attempts. ${login.error.message}.`
      : login.error.status === 401 ? "Wrong username or password."
      : login.error.code === "NETWORK_ERROR" ? "Backend unreachable. Is it running?"
      : login.error.message
    : login.error ? String(login.error) : null;

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    login.mutate({ username: username.trim(), password }, { onSuccess: () => router.replace(next) });
  };

  return (
    <div className="flex min-h-screen items-center justify-center p-4">
      <form onSubmit={submit} className="w-full max-w-sm rounded-lg border border-slate-200 bg-white p-6 shadow-sm">
        <div className="mb-1 text-2xl font-semibold">Fuel<span className="text-accent">Ops</span></div>
        <p className="mb-5 text-sm text-slate-500">Fuel supply decision support · simulated data only</p>

        <label className="mb-3 block text-sm">
          <span className="text-slate-700">Username</span>
          <input value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username" autoFocus required maxLength={80}
            className="mt-1 w-full rounded border border-slate-300 px-3 py-2 focus:border-accent focus:outline-none" />
        </label>
        <label className="mb-4 block text-sm">
          <span className="text-slate-700">Password</span>
          <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password"
            required={!USE_MOCKS} maxLength={200}
            className="mt-1 w-full rounded border border-slate-300 px-3 py-2 focus:border-accent focus:outline-none" />
        </label>

        {error && <p role="alert" className="mb-3 rounded bg-critical/10 px-3 py-2 text-sm text-critical">{error}</p>}

        <button type="submit" disabled={login.isPending || !username.trim()}
          className="w-full rounded bg-accent py-2 text-sm font-medium text-white hover:bg-accent/90 disabled:opacity-50">
          {login.isPending ? "Signing in…" : "Sign in"}
        </button>
        {USE_MOCKS && <p className="mt-3 text-xs text-watch">Mock mode: any username works; role comes from NEXT_PUBLIC_MOCK_ROLE.</p>}
      </form>
    </div>
  );
}
