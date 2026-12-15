"use client";

import { isApiError } from "@slotsense/api-client/errors";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";

function makeQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 15_000,
        // 4xx answers and contract mismatches will not fix themselves; only retry transport and 5xx failures.
        retry: (failureCount, error) => {
          if (isApiError(error) && (error.isClientError || error.code === "BAD_RESPONSE")) return false;
          return failureCount < 2;
        },
      },
      mutations: { retry: false },
    },
  });
}

export function Providers({ children }: { children: ReactNode }) {
  const [queryClient] = useState(makeQueryClient);
  return <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>;
}
