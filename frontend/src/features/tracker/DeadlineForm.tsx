import { useState, type FormEvent } from "react";
import { ErrorAlert, ServerWakeupBanner, SkeletonBlock } from "../../components/Feedback";
import { helperClass } from "../../lib/styles";
import { useWakeupNotice } from "../../lib/useWakeup";
import type { Deadline } from "../../lib/types";
import { DeadlineFields } from "./DeadlineFields";
import {
  deadlineToDraft,
  emptyDeadlineDraft,
  evaluateDeadlineDraft,
  type DeadlineDraft,
} from "./deadlineDraft";
import type { DeadlinePayload } from "./trackerApi";

export function DeadlineForm({
  initial,
  userTimeZone,
  submitLabel,
  pending,
  error,
  onSubmit,
  onCancel,
  idPrefix,
}: {
  initial?: Deadline;
  userTimeZone: string;
  submitLabel: string;
  pending: boolean;
  error: unknown;
  onSubmit: (payload: DeadlinePayload) => void;
  onCancel: () => void;
  idPrefix: string;
}) {
  const [draft, setDraft] = useState<DeadlineDraft>(() =>
    initial ? deadlineToDraft(initial) : emptyDeadlineDraft("final"),
  );
  const [formErrors, setFormErrors] = useState<string[]>([]);
  const wakeup = useWakeupNotice(pending, error);

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const evaluation = evaluateDeadlineDraft(draft, initial);
    setFormErrors(evaluation.errors);
    if (!evaluation.payload) {
      return;
    }
    onSubmit(evaluation.payload);
  }

  return (
    <form onSubmit={handleSubmit} noValidate className="space-y-3">
      <ServerWakeupBanner show={wakeup} />
      <DeadlineFields
        value={draft}
        onChange={(next) => {
          setDraft(next);
          if (formErrors.length > 0) {
            setFormErrors([]);
          }
        }}
        userTimeZone={userTimeZone}
        initial={initial}
        idPrefix={idPrefix}
        errors={formErrors}
        showConfirmedToggle={initial != null}
      />
      {error ? <ErrorAlert error={error} fallback="Could not save the deadline." /> : null}
      <div className="flex flex-wrap items-center gap-3">
        <button
          type="submit"
          disabled={pending}
          className="rounded-md border border-teal-700 bg-teal-700 px-3 py-1.5 text-sm font-medium text-white transition-colors hover:bg-teal-800 disabled:cursor-not-allowed disabled:opacity-60 dark:border-teal-500 dark:bg-teal-600 dark:hover:bg-teal-500"
        >
          {pending ? "Saving…" : submitLabel}
        </button>
        <button
          type="button"
          onClick={onCancel}
          disabled={pending}
          className="rounded-md border border-stone-300 bg-stone-50 px-3 py-1.5 text-sm font-medium text-stone-800 transition-colors hover:bg-stone-100 disabled:cursor-not-allowed disabled:opacity-60 dark:border-stone-700 dark:bg-stone-800 dark:text-stone-100 dark:hover:bg-stone-700"
        >
          Cancel
        </button>
        <span className={helperClass}>
          Saved values stay confirmed; edits only change what you submit.
        </span>
      </div>
    </form>
  );
}

export function DeadlineFormLoading() {
  return <SkeletonBlock lines={4} />;
}
