import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError, apiGet, apiPost, isWakeupStatus } from "../../lib/api";

export interface MeResponse {
  id: string;
  email: string;
  display_name: string | null;
  avatar_url: string | null;
  time_zone: string | null;
}

async function fetchMe(signal?: AbortSignal): Promise<MeResponse | null> {
  try {
    return await apiGet<MeResponse>("/api/v1/me", signal);
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) {
      return null;
    }
    throw error;
  }
}

function isHttpsUrl(value: string | null): value is string {
  return typeof value === "string" && value.startsWith("https://");
}

export function SessionCard() {
  const queryClient = useQueryClient();
  const meQuery = useQuery({
    queryKey: ["me"],
    queryFn: ({ signal }) => fetchMe(signal),
    retry: 1,
    retryDelay: 1500,
  });

  const logoutMutation = useMutation({
    mutationFn: () => apiPost<{ status: "ok" }>("/api/v1/auth/logout"),
    onSuccess: () => {
      queryClient.setQueryData<MeResponse | null>(["me"], null);
    },
  });

  const errorOrFailure = meQuery.error ?? meQuery.failureReason;
  const isWaking = errorOrFailure instanceof ApiError && isWakeupStatus(errorOrFailure.status);

  let badgeLabel = "Checking session";
  let badgeClasses =
    "border-stone-300 bg-stone-100 text-stone-700 dark:border-stone-700 dark:bg-stone-800 dark:text-stone-200";

  if (meQuery.isSuccess && meQuery.data !== null) {
    badgeLabel = "Signed in";
    badgeClasses =
      "border-teal-300 bg-teal-50 text-teal-900 dark:border-teal-800 dark:bg-teal-950 dark:text-teal-200";
  } else if (meQuery.isSuccess) {
    badgeLabel = "Signed out";
    badgeClasses =
      "border-stone-300 bg-stone-100 text-stone-700 dark:border-stone-700 dark:bg-stone-800 dark:text-stone-200";
  } else if (isWaking) {
    badgeLabel = "Backend waking";
    badgeClasses =
      "border-amber-300 bg-amber-50 text-amber-950 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-200";
  } else if (meQuery.isError) {
    badgeLabel = "Session unavailable";
    badgeClasses =
      "border-red-300 bg-red-50 text-red-900 dark:border-red-900 dark:bg-red-950 dark:text-red-200";
  }

  return (
    <section
      aria-labelledby="account-heading"
      className="rounded-lg border border-stone-200 bg-white p-5 shadow-sm dark:border-stone-800 dark:bg-stone-900"
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2
          id="account-heading"
          className="text-base font-semibold text-stone-900 dark:text-stone-100"
        >
          Account
        </h2>
        <span
          role="status"
          aria-live="polite"
          className={`inline-flex items-center rounded-md border px-2.5 py-1 text-xs font-medium ${badgeClasses}`}
        >
          {badgeLabel}
        </span>
      </div>

      {meQuery.isPending ? (
        <p className="mt-2 text-sm text-stone-600 dark:text-stone-300">
          Checking whether you are signed in…
        </p>
      ) : meQuery.isError ? (
        <div className="mt-2 space-y-3">
          <p role="alert" className="text-sm text-red-800 dark:text-red-300">
            {isWaking
              ? "The backend is waking up. Session status will be available shortly."
              : errorOrFailure instanceof Error
                ? errorOrFailure.message
                : "Could not check your session."}
          </p>
          <button
            type="button"
            onClick={() => void meQuery.refetch()}
            disabled={meQuery.isFetching}
            className="rounded-md border border-stone-300 bg-stone-50 px-3 py-1.5 text-sm font-medium text-stone-800 transition-colors hover:bg-stone-100 disabled:cursor-not-allowed disabled:opacity-60 dark:border-stone-700 dark:bg-stone-800 dark:text-stone-100 dark:hover:bg-stone-700"
          >
            {meQuery.isFetching ? "Checking…" : "Retry session check"}
          </button>
        </div>
      ) : meQuery.data ? (
        <div className="mt-3 space-y-3">
          <div className="flex items-center gap-3">
            {isHttpsUrl(meQuery.data.avatar_url) ? (
              <img
                src={meQuery.data.avatar_url}
                alt=""
                referrerPolicy="no-referrer"
                className="h-10 w-10 rounded-full border border-stone-200 dark:border-stone-700"
              />
            ) : null}
            <div className="min-w-0">
              <p className="truncate text-sm font-medium text-stone-900 dark:text-stone-100">
                {meQuery.data.display_name || meQuery.data.email}
              </p>
              <p className="truncate text-sm text-stone-600 dark:text-stone-300">
                {meQuery.data.email}
              </p>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-3">
            <button
              type="button"
              onClick={() => logoutMutation.mutate()}
              disabled={logoutMutation.isPending}
              className="rounded-md border border-stone-300 bg-stone-50 px-3 py-1.5 text-sm font-medium text-stone-800 transition-colors hover:bg-stone-100 disabled:cursor-not-allowed disabled:opacity-60 dark:border-stone-700 dark:bg-stone-800 dark:text-stone-100 dark:hover:bg-stone-700"
            >
              {logoutMutation.isPending ? "Signing out…" : "Sign out"}
            </button>
            {logoutMutation.isError ? (
              <p role="alert" className="text-sm text-red-800 dark:text-red-300">
                {logoutMutation.error instanceof Error
                  ? logoutMutation.error.message
                  : "Could not sign out. Please try again."}
              </p>
            ) : null}
          </div>
        </div>
      ) : (
        <div className="mt-2 space-y-3">
          <p className="text-sm text-stone-600 dark:text-stone-300">
            Sign in with Google to keep your opportunities and deadlines tied to your account. Only
            your basic profile (email, name, and avatar) is requested.
          </p>
          <a
            href="/api/v1/auth/google/start"
            className="inline-flex items-center rounded-md border border-stone-300 bg-stone-50 px-3 py-1.5 text-sm font-medium text-stone-800 transition-colors hover:bg-stone-100 dark:border-stone-700 dark:bg-stone-800 dark:text-stone-100 dark:hover:bg-stone-700"
          >
            Sign in with Google
          </a>
        </div>
      )}
    </section>
  );
}
