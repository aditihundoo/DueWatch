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
          workspace. Sign in with Google to keep your opportunities, deadlines, and document
          checklist tied to your account.
        </p>
      </div>

      <SessionCard />

      <HealthStatusCard />
    </div>
  );
}
