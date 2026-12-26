"use client";

import { useState } from "react";
import { QueryCache, QueryClient, QueryClientProvider } from "@tanstack/react-query";

import { ApiError } from "@/lib/api/client";
import { signInPathFor } from "@/lib/auth/routes";

/*
 * One QueryClient per browser tab. Failed requests are not retried when the
 * server has answered (a 404 or 422 will not change on a retry); only lost
 * connections and server errors get one more try.
 *
 * A query that answers 401 means the session ended while the page was open:
 * go to Sign in, which brings the person back to this page afterwards.
 * Mutations handle 401 themselves, because Sign in's own 401 means a wrong
 * password, not an ended session.
 */
function makeQueryClient() {
  return new QueryClient({
    queryCache: new QueryCache({
      onError: (error) => {
        if (error instanceof ApiError && error.code === "unauthenticated") {
          window.location.assign(signInPathFor(window.location.pathname + window.location.search));
        }
      },
    }),
    defaultOptions: {
      queries: {
        staleTime: 30_000,
        refetchOnWindowFocus: false,
        retry: (failureCount, error) =>
          failureCount < 1 &&
          (!(error instanceof ApiError) || error.code === "network_error" || error.status >= 500),
      },
      // "always": without a connection a change fails at once and the page says so.
      // By default it would wait unseen, then be sent when the connection is back.
      mutations: { retry: false, networkMode: "always" },
    },
  });
}

export function Providers({ children }: { children: React.ReactNode }) {
  const [queryClient] = useState(makeQueryClient);
  return <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>;
}
