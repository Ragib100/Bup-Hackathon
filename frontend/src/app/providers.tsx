"use client";
import { useState } from "react";
import { QueryCache, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ApiError } from "../api/client";

export default function Providers({ children }: { children: React.ReactNode }) {
  // One client per browser tab (useState keeps it across re-renders).
  const [queryClient] = useState(() => {
    const qc: QueryClient = new QueryClient({
      defaultOptions: { queries: { refetchInterval: 5000, retry: 1 } },
      // Session expired mid-use → re-check /auth/me; the layout's guard then sends the user to /login.
      queryCache: new QueryCache({
        onError: (error, query) => {
          if (error instanceof ApiError && error.status === 401 && query.queryKey[0] !== "me") {
            qc.invalidateQueries({ queryKey: ["me"] });
          }
        },
      }),
    });
    return qc;
  });
  return <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>;
}
