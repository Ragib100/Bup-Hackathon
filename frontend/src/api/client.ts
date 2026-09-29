// Fetch wrapper for the backend. Never calls the simulator directly.
// NEXT_PUBLIC_USE_MOCKS=true answers from src/mocks instead (shapes = docs/CONTRACTS.md).
import type { ErrorCode } from "../lib/types";

export const USE_MOCKS = process.env.NEXT_PUBLIC_USE_MOCKS === "true";

export class ApiError extends Error {
  constructor(public status: number, public code: ErrorCode | string, message: string) { super(message); }
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  if (USE_MOCKS) {
    const { mockApi } = await import("../mocks");
    return mockApi<T>(path, init);
  }
  let res: Response;
  try {
    res = await fetch(`/api${path}`, {
      credentials: "include",
      headers: { "Content-Type": "application/json" },
      ...init,
    });
  } catch {
    throw new ApiError(0, "NETWORK_ERROR", "Backend unreachable");
  }
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new ApiError(res.status, body?.error?.code ?? `HTTP_${res.status}`, body?.error?.message ?? res.statusText);
  }
  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}
