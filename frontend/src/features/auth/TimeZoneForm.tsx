import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { apiPatch } from "../../lib/api";
import { formatZoneLabel, isValidTimeZone } from "../../lib/datetime";
import { normalizeTimeZone } from "../../lib/timeZones";
import { labelClass } from "../../lib/styles";
import { useWakeupNotice } from "../../lib/useWakeup";
import { ErrorAlert, ServerWakeupBanner } from "../../components/Feedback";
import { TimeZoneSelect } from "../../components/TimeZoneSelect";
import { ME_QUERY_KEY, browserTimeZone, useMeQuery } from "./useMe";
import type { MeResponse } from "../../lib/types";

export function TimeZoneForm() {
  const queryClient = useQueryClient();
  const meQuery = useMeQuery();
  const me = meQuery.data ?? null;
  const savedTimeZone = normalizeTimeZone(me?.time_zone ?? "");
  const [draftTimeZone, setDraftTimeZone] = useState<string | null>(null);
  const timeZone = draftTimeZone ?? savedTimeZone;
  const [formError, setFormError] = useState<string | null>(null);
  const [savedMessage, setSavedMessage] = useState<string | null>(null);

  const mutation = useMutation({
    mutationFn: (value: string) => apiPatch<MeResponse>("/api/v1/me", { time_zone: value }),
    onSuccess: async (updated, submittedValue) => {
      const savedZone = normalizeTimeZone(updated.time_zone ?? submittedValue);
      await queryClient.cancelQueries({ queryKey: ME_QUERY_KEY });
      queryClient.setQueryData<MeResponse | null>(ME_QUERY_KEY, (previous) => ({
        ...(previous ?? updated),
        ...updated,
        time_zone: savedZone,
      }));
      void queryClient.invalidateQueries({ queryKey: ["dashboard"] });
      setDraftTimeZone(savedZone);
      setFormError(null);
      setSavedMessage("Time zone saved.");
    },
  });

  const wakeup = useWakeupNotice(mutation.isPending, mutation.error);
  const saving = mutation.isPending;

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSavedMessage(null);
    const candidate = normalizeTimeZone(timeZone);
    if (!candidate) {
      setFormError("Please choose a time zone.");
      return;
    }
    if (!isValidTimeZone(candidate)) {
      setFormError("Choose a valid time zone from the list.");
      return;
    }
    setFormError(null);
    mutation.mutate(candidate);
  }

  const currentZone = me?.time_zone ? normalizeTimeZone(me.time_zone) : null;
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
          converted from the source zone starting at 00:00.
        </p>
      </div>

      <form onSubmit={handleSubmit} noValidate className="space-y-3">
        <div>
          <label htmlFor="time-zone-input" className={labelClass}>
            Time zone
          </label>
          <div className="flex flex-col gap-2 sm:flex-row sm:items-start">
            <div className="min-w-0 flex-1">
              <TimeZoneSelect
                id="time-zone-input"
                value={timeZone}
                onChange={(next) => {
                  setDraftTimeZone(next);
                  setSavedMessage(null);
                  setFormError(null);
                }}
              />
            </div>
            <button
              type="button"
              onClick={() => {
                setDraftTimeZone(browserTimeZone());
                setSavedMessage(null);
                setFormError(null);
              }}
              className="mt-1 shrink-0 rounded-md border border-stone-300 bg-stone-50 px-3 py-2 text-sm font-medium text-stone-800 hover:bg-stone-100 dark:border-stone-700 dark:bg-stone-800 dark:text-stone-100 dark:hover:bg-stone-700"
            >
              Use browser time zone
            </button>
          </div>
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
