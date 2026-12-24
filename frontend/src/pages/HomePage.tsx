import { DEFAULT_APP_NAME } from "../lib/config";
import { SessionCard } from "../features/auth/SessionCard";
import { HealthStatusCard } from "../features/health/HealthStatusCard";

export function HomePage() {
  return (
    <div className="space-y-6">
      <div className="space-y-2">
        <h1 className="text-2xl font-semibold tracking-tight text-stone-900 sm:text-3xl dark:text-stone-50">
          {DEFAULT_APP_NAME}
        </h1>
        <p className="max-w-2xl text-sm leading-relaxed text-stone-600 sm:text-base dark:text-stone-300">
          Track Master&apos;s programmes, scholarships, internships, and job deadlines in one calm
          workspace. Pages are checked on schedule and meaningful changes wait for your confirmation
          before updating anything.
        </p>
      </div>

      <SessionCard />

      <HealthStatusCard />

      <section
        aria-labelledby="phase-heading"
        className="rounded-lg border border-stone-200 bg-stone-100/70 p-5 dark:border-stone-800 dark:bg-stone-900/50"
      >
        <h2
          id="phase-heading"
          className="text-sm font-semibold uppercase tracking-wide text-stone-600 dark:text-stone-400"
        >
          Phase 1 — Accounts
        </h2>
        <p className="mt-2 text-sm text-stone-700 dark:text-stone-300">
          Google sign-in uses OAuth 2.0 with PKCE through the same-origin{" "}
          <code className="font-mono text-xs">/api/*</code> proxy. Sessions are stored server-side
          in Postgres with <code className="font-mono text-xs">HttpOnly</code> cookies and
          CSRF-protected sign-out. Opportunity tracking follows in this phase.
        </p>
      </section>
    </div>
  );
}
