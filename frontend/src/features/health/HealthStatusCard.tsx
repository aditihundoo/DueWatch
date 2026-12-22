import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ApiError, apiGet, isWakeupStatus } from "../../lib/api";

export interface HealthResponse {
  status: "ok";
  app_name: string;
  version: string;
}

const COLD_START_HINT_MS = 3000;

export function HealthStatusCard() {
  const [slowRequest, setSlowRequest] = useState(false);

  const healthQuery = useQuery({
    queryKey: ["health"],
    queryFn: ({ signal }) => apiGet<HealthResponse>("/api/v1/health", signal),
    retry: 1,
    retryDelay: 1500,
    staleTime: 60_000,
  });

  useEffect(() => {
    if (!healthQuery.isFetching) {
      setSlowRequest(false);
      return;
    }
    const timer = window.setTimeout(() => setSlowRequest(true), COLD_START_HINT_MS);
    return () => window.clearTimeout(timer);
  }, [healthQuery.isFetching]);

  const errorOrFailure = healthQuery.error ?? healthQuery.failureReason;
  const isWaking =
    slowRequest || (errorOrFailure instanceof ApiError && isWakeupStatus(errorOrFailure.status));

  let badgeLabel = "Checking API";
  let badgeClasses =
    "border-stone-300 bg-stone-100 text-stone-700 dark:border-stone-700 dark:bg-stone-800 dark:text-stone-200";
  let description = "Contacting the liveness endpoint (does not wake the database).";

  if (healthQuery.isSuccess) {
    badgeLabel = "API reachable";
    badgeClasses =
      "border-teal-300 bg-teal-50 text-teal-900 dark:border-teal-800 dark:bg-teal-950 dark:text-teal-200";
    description = `Running ${healthQuery.data.app_name} v${healthQuery.data.version}. Database remains asleep until needed.`;
  } else if (isWaking) {
    badgeLabel = "Server waking up";
    badgeClasses =
      "border-amber-300 bg-amber-50 text-amber-950 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-200";
    description =
      "The free-tier backend sleeps when idle and can take up to 60 seconds to start. You can retry shortly.";
  } else if (healthQuery.isError) {
    badgeLabel = "API unavailable";
    badgeClasses =
      "border-red-300 bg-red-50 text-red-900 dark:border-red-900 dark:bg-red-950 dark:text-red-200";
    description =
      healthQuery.error instanceof Error
        ? healthQuery.error.message
        : "Could not reach the backend service.";
  }

  return (
    <section
      aria-labelledby="system-status-heading"
      className="rounded-lg border border-stone-200 bg-white p-5 shadow-sm dark:border-stone-800 dark:bg-stone-900"
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2
          id="system-status-heading"
          className="text-base font-semibold text-stone-900 dark:text-stone-100"
        >
          Service status
        </h2>
        <span
          role="status"
          aria-live="polite"
          className={`inline-flex items-center rounded-md border px-2.5 py-1 text-xs font-medium ${badgeClasses}`}
        >
          {badgeLabel}
        </span>
      </div>
      <p className="mt-2 text-sm text-stone-600 dark:text-stone-300">{description}</p>
      <div className="mt-4 flex items-center gap-3">
        <button
          type="button"
          onClick={() => void healthQuery.refetch()}
          disabled={healthQuery.isFetching}
          className="rounded-md border border-stone-300 bg-stone-50 px-3 py-1.5 text-sm font-medium text-stone-800 transition-colors hover:bg-stone-100 disabled:cursor-not-allowed disabled:opacity-60 dark:border-stone-700 dark:bg-stone-800 dark:text-stone-100 dark:hover:bg-stone-700"
        >
          {healthQuery.isFetching ? "Checking…" : "Check again"}
        </button>
        <span className="text-xs text-stone-500 dark:text-stone-400">
          Endpoint: <code className="font-mono">GET /api/v1/health</code>
        </span>
      </div>
    </section>
  );
}
