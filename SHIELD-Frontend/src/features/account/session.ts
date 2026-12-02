import { useQuery } from "@tanstack/react-query";
import { shieldClient } from "@/lib/api/client";
import { ShieldApiError } from "@/lib/api/errors";

export const sessionQueryKey = ["currentUser"] as const;

export function useCurrentUser() {
  return useQuery({
    queryKey: sessionQueryKey,
    queryFn: async ({ signal }) => {
      try {
        return await shieldClient.me(signal);
      } catch (error) {
        if (error instanceof ShieldApiError && error.status === 401) return null;
        throw error;
      }
    },
    retry: false,
    staleTime: 0,
    refetchOnWindowFocus: true,
  });
}
