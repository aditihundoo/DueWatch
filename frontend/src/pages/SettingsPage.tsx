import { Link } from "react-router-dom";
import { cardClass } from "../lib/styles";
import { EmailSettings } from "../features/auth/EmailSettings";
import { SessionCard } from "../features/auth/SessionCard";
import { TimeZoneForm } from "../features/auth/TimeZoneForm";

export function SettingsPage() {
  return (
    <div className="space-y-5">
      <div className="space-y-1">
        <Link
          to="/"
          className="text-sm font-medium text-teal-800 underline-offset-2 hover:underline dark:text-teal-300"
        >
          {"\u2190"} Dashboard
        </Link>
        <h1 className="text-2xl font-semibold tracking-tight text-stone-900 dark:text-stone-50">
          Settings
        </h1>
      </div>

      <section aria-labelledby="time-zone-heading" className={cardClass}>
        <h2
          id="time-zone-heading"
          className="text-base font-semibold text-stone-900 dark:text-stone-100"
        >
          Time zone
        </h2>
        <p className="mb-4 mt-2 text-sm text-stone-600 dark:text-stone-300">
          Choose the time zone used to show deadlines and urgency groups. The server validates the
          zone name.
        </p>
        <TimeZoneForm />
      </section>

      <section aria-labelledby="email-reminders-heading" className={cardClass}>
        <h2
          id="email-reminders-heading"
          className="text-base font-semibold text-stone-900 dark:text-stone-100"
        >
          Email reminders
        </h2>
        <EmailSettings />
      </section>

      <SessionCard />
    </div>
  );
}
