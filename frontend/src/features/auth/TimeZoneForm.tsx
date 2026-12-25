import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { apiPatch } from "../../lib/api";
import { formatZoneLabel } from "../../lib/datetime";
import { inputClass, labelClass } from "../../lib/styles";
import { useWakeupNotice } from "../../lib/useWakeup";
import { ErrorAlert, ServerWakeupBanner } from "../../components/Feedback";
import { ME_QUERY_KEY, browserTimeZone, useMeQuery } from "./useMe";
import type { MeResponse } from "../../lib/types";

const COMMON_TIME_ZONES = [
  "UTC",
  "Etc/GMT+12",
  "Europe/Paris",
  "Europe/London",
  "America/New_York",
  "America/Chicago",
  "America/Denver",
  "America/Los_Angeles",
  "America/Toronto",
  "America/Vancouver",
  "America/Halifax",
  "America/Sao_Paulo",
  "Africa/Lagos",
  "Africa/Johannesburg",
  "Africa/Nairobi",
  "Asia/Dubai",
  "Asia/Kolkata",
  "Asia/Singapore",
  "Asia/Hong_Kong",
  "Asia/Shanghai",
  "Asia/Tokyo",
  "Asia/Seoul",
  "Australia/Sydney",
  "Australia/Perth",
  "Pacific/Auckland",
] as const;

const CITY_SEARCH_ZONES = [
  "America/New_York",
  "America/Chicago",
  "America/Denver",
  "America/Los_Angeles",
  "America/Toronto",
  "America/Vancouver",
  "America/Halifax",
  "Europe/London",
  "Europe/Paris",
  "Europe/Berlin",
  "Europe/Rome",
  "Europe/Madrid",
  "Europe/Amsterdam",
  "Europe/Stockholm",
  "Europe/Warsaw",
  "Europe/Athens",
  "Africa/Lagos",
  "Africa/Johannesburg",
  "Africa/Nairobi",
  "Asia/Dubai",
  "Asia/Kolkata",
  "Asia/Singapore",
  "Asia/Hong_Kong",
  "Asia/Shanghai",
  "Asia/Tokyo",
  "Asia/Seoul",
  "Australia/Sydney",
  "Australia/Perth",
  "Pacific/Auckland",
] as const;

export function TimeZoneForm() {
  const queryClient = useQueryClient();
  const meQuery = useMeQuery();
  const me = meQuery.data ?? null;
  const [timeZone, setTimeZone] = useState(me?.time_zone ?? "");
  const [formError, setFormError] = useState<string | null>(null);
  const [savedMessage, setSavedMessage] = useState<string | null>(null);

  const mutation = useMutation({
    mutationFn: (value: string) => apiPatch<MeResponse>("/api/v1/me", { time_zone: value }),
    onSuccess: (updated) => {
      queryClient.setQueryData<MeResponse>(ME_QUERY_KEY, updated);
      void queryClient.invalidateQueries({ queryKey: ["dashboard"] });
      setTimeZone(updated.time_zone ?? "");
      setFormError(null);
      setSavedMessage("Time zone saved.");
    },
  });

  const wakeup = useWakeupNotice(mutation.isPending, mutation.error);
  const saving = mutation.isPending;

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSavedMessage(null);
    const candidate = timeZone.trim();
    if (!candidate) {
      setFormError("Enter a time zone, such as UTC.");
      return;
    }
    // Validate IANA time zone (case-insensitive)
    try {
      new Intl.DateTimeFormat("en-US", { timeZone: candidate });
    } catch {
      setFormError("That is not a recognised IANA time zone. Try a name like America/Toronto.");
      return;
    }
    setFormError(null);
    mutation.mutate(candidate);
  }

  const currentZone = me?.time_zone ?? null;
  const error = formError ?? (mutation.isError ? mutation.error : null);

  return (
    <div className="space-y-4">
      <ServerWakeupBanner show={wakeup} />
      <div className="space-y-1 text-sm text-stone-700 dark:text-stone-300">
        {currentZone ? (
          <p>
            Current saved time zone:{" "}
            <strong className="font-semibold text-stone-900 dark:text-stone-100">
              {formatZoneLabel(currentZone, new Date())}
            </strong>
          </p>
        ) : (
          <p>
            No time zone saved yet. Until you set one, dates use your browser time zone (
            {formatZoneLabel(browserTimeZone(), new Date())}).
          </p>
        )}
        <p className="text-xs leading-relaxed text-stone-600 dark:text-stone-400">
          Deadlines are shown in this time zone. Date-only deadlines keep their source date and are
          converted from the source zone using 00:00 as the cutoff.
        </p>
      </div>

      <form onSubmit={handleSubmit} noValidate className="space-y-3">
        <div>
          <label htmlFor="time-zone-input" className={labelClass}>
            IANA time zone
          </label>
          <div className="flex flex-col gap-2 sm:flex-row">
            <input
              id="time-zone-input"
              type="text"
              list="time-zone-options"
              value={timeZone}
              onChange={(event) => {
                setTimeZone(event.target.value);
                setSavedMessage(null);
                setFormError(null);
              }}
              placeholder="e.g. America/Toronto"
              autoComplete="off"
              className={inputClass}
            />
            <button
              type="button"
              onClick={() => {
                setTimeZone(browserTimeZone());
                setSavedMessage(null);
                setFormError(null);
              }}
              className="mt-1 shrink-0 rounded-md border border-stone-300 bg-stone-50 px-3 py-2 text-sm font-medium text-stone-800 hover:bg-stone-100 dark:border-stone-700 dark:bg-stone-800 dark:text-stone-100 dark:hover:bg-stone-700"
            >
              Use browser time zone
            </button>
          </div>
          <datalist id="time-zone-options">
            {COMMON_TIME_ZONES.map((zone) => (
              <option key={zone} value={zone} />
            ))}
            {CITY_SEARCH_ZONES.map((zone) => (
              <option key={zone} value={zone} />
            ))}
          </datalist>
          <p className="mt-1 text-xs text-stone-600 dark:text-stone-400">
            Use an IANA name such as America/Toronto or Europe/London.
          </p>
        </div>

        {error ? <ErrorAlert error={error} fallback="Could not save time zone." /> : null}

        {savedMessage ? (
          <p role="status" className="text-sm text-teal-800 dark:text-teal-300">
            {savedMessage}
          </p>
        ) : null}

        <button
          type="submit"
          disabled={saving}
          className="rounded-md border border-teal-700 bg-teal-700 px-3 py-1.5 text-sm font-medium text-white transition-colors hover:bg-teal-800 disabled:cursor-not-allowed disabled:opacity-60 dark:border-teal-500 dark:bg-teal-600 dark:hover:bg-teal-500"
        >
          {saving ? "Saving…" : "Save time zone"}
        </button>
      </form>
    </div>
  );
}
