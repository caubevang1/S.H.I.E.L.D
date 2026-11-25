import { useQuery } from "@tanstack/react-query";
import { trustPayClient } from "@/lib/api/client";
import { TrustPayApiError } from "@/lib/api/errors";

export const sessionQueryKey = ["currentUser"] as const;

export function useCurrentUser() {
  return useQuery({
    queryKey: sessionQueryKey,
    queryFn: async ({ signal }) => {
      try {
        return await trustPayClient.me(signal);
      } catch (error) {
        if (error instanceof TrustPayApiError && error.status === 401) return null;
        throw error;
      }
    },
    retry: false,
    staleTime: 0,
    refetchOnWindowFocus: true,
  });
}
