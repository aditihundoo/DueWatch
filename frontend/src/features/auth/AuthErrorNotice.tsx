import { useSearchParams } from "react-router-dom";

const AUTH_ERROR_MESSAGES: Record<string, string> = {
  account_conflict: "This Google account could not be linked. Please try again.",
  auth_rate_limited: "Too many sign-in attempts. Please wait a moment and try again.",
  auth_unavailable: "Sign-in is temporarily unavailable. Please try again.",
  google_oauth_not_configured: "Google sign-in is unavailable right now. Please try again later.",
  google_signin_cancelled: "Google sign-in was cancelled. Please try again when you are ready.",
  google_signin_failed: "Google sign-in could not be completed. Please try again.",
  invalid_google_token: "Google sign-in could not be verified. Please try again.",
  invalid_oauth_callback: "Google did not return a complete sign-in response. Please try again.",
  invalid_oauth_state:
    "That sign-in attempt expired or was replaced by another sign-in. Please try again.",
  signin_failed: "Sign-in could not be completed. Please try again.",
};

const FALLBACK_AUTH_ERROR_MESSAGE = "Sign-in could not be completed. Please try again.";

export function AuthErrorNotice() {
  const [searchParams] = useSearchParams();
  if (!searchParams.has("auth_error")) {
    return null;
  }

  const code = searchParams.get("auth_error") ?? "";
  const message = AUTH_ERROR_MESSAGES[code] ?? FALLBACK_AUTH_ERROR_MESSAGE;

  return (
    <div
      role="alert"
      className="mb-5 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-950 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-100"
    >
      <p>{message}</p>
      <a
        href="/api/v1/auth/google/start"
        className="shrink-0 rounded-md border border-amber-400 bg-white px-3 py-1.5 text-sm font-medium text-amber-950 hover:bg-amber-100 dark:border-amber-700 dark:bg-amber-900 dark:text-amber-50 dark:hover:bg-amber-800"
      >
        Try again
      </a>
    </div>
  );
}
