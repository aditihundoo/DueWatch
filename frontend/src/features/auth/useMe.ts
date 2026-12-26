import { useQuery } from "@tanstack/react-query";
import { ApiError, apiGet } from "../../lib/api";
import { normalizeTimeZone } from "../../lib/timeZones";
import type { MeResponse } from "../../lib/types";

export const ME_QUERY_KEY = ["me"] as const;

export async function fetchMe(signal?: AbortSignal): Promise<MeResponse | null> {
  try {
    return await apiGet<MeResponse>("/api/v1/me", signal);
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) {
      return null;
    }
    throw error;
  }
}

export function useMeQuery() {
  return useQuery({
    queryKey: ME_QUERY_KEY,
    queryFn: ({ signal }) => fetchMe(signal),
    retry: 1,
    retryDelay: 1500,
  });
}

export function browserTimeZone(): string {
  try {
    const zone = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
    return normalizeTimeZone(zone);
  } catch {
    return normalizeTimeZone("UTC");
  }
}

export function effectiveUserTimeZone(me: MeResponse | null | undefined): string {
  return normalizeTimeZone(me?.time_zone || browserTimeZone());
}
