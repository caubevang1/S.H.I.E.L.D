import { QueryClient } from "@tanstack/react-query";

export function createTrustPayQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        retry: 1,
        staleTime: 10_000,
        refetchOnWindowFocus: false,
      },
      mutations: {
        // Doc 08 §10.1 & Doc 07 §4: NEVER auto-retry financial or stateful mutations.
        retry: false,
      },
    },
  });
}
