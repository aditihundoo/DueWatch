import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { ErrorAlert, SkeletonBlock } from "../../components/Feedback";
import { sortDeadlines } from "../../lib/datetime";
import { buttonClass, cardClass, panelTitleClass } from "../../lib/styles";
import type { Deadline } from "../../lib/types";
import { DeadlineForm } from "./DeadlineForm";
import { DeadlineBadges, DeadlineSummary } from "./DeadlineDisplay";
import {
  createDeadline,
  deadlinesQueryKey,
  deleteDeadline,
  documentsQueryKey,
  updateDeadline,
  DASHBOARD_QUERY_KEY,
  type DeadlinePayload,
} from "./trackerApi";

export function DeadlineSection({
  opportunityId,
  deadlines,
  userTimeZone,
  isLoading,
  error,
  onRetry,
}: {
  opportunityId: string;
  deadlines: Deadline[];
  userTimeZone: string;
  isLoading: boolean;
  error: unknown;
  onRetry: () => void;
}) {
  const queryClient = useQueryClient();
  const [adding, setAdding] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: deadlinesQueryKey(opportunityId) });
    void queryClient.invalidateQueries({ queryKey: documentsQueryKey(opportunityId) });
    void queryClient.invalidateQueries({ queryKey: DASHBOARD_QUERY_KEY });
  };

  const createMutation = useMutation({
    mutationFn: (payload: DeadlinePayload) => createDeadline(opportunityId, payload),
    onSuccess: () => {
      invalidate();
      setAdding(false);
    },
  });

  const updateMutation = useMutation({
    mutationFn: ({ deadlineId, payload }: { deadlineId: string; payload: DeadlinePayload }) =>
      updateDeadline(deadlineId, payload),
    onSuccess: () => {
      invalidate();
      setEditingId(null);
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (deadlineId: string) => deleteDeadline(deadlineId),
    onSuccess: () => {
      invalidate();
      setDeletingId(null);
    },
  });

  const sorted = sortDeadlines(deadlines);

  return (
    <section aria-labelledby="deadlines-heading" className={`${cardClass} space-y-4`}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id="deadlines-heading" className={panelTitleClass}>
          Deadlines
        </h2>
        <button
          type="button"
          onClick={() => {
            createMutation.reset();
            setAdding(true);
          }}
          disabled={adding}
          className={buttonClass("quiet")}
        >
          + Add deadline
        </button>
      </div>

      {adding ? (
        <div className="rounded-md border border-stone-300 bg-stone-50 p-3 dark:border-stone-700 dark:bg-stone-950">
          <h3 className="mb-3 text-sm font-semibold text-stone-900 dark:text-stone-100">
            Add deadline
          </h3>
          <DeadlineForm
            userTimeZone={userTimeZone}
            submitLabel="Save deadline"
            pending={createMutation.isPending}
            error={createMutation.error}
            onSubmit={(payload) => createMutation.mutate(payload)}
            onCancel={() => {
              setAdding(false);
              createMutation.reset();
            }}
            idPrefix={`add-deadline-${opportunityId}`}
          />
        </div>
      ) : null}

      {isLoading ? (
        <SkeletonBlock lines={3} />
      ) : error ? (
        <ErrorAlert error={error} fallback="Could not load deadlines." onRetry={onRetry} />
      ) : sorted.length === 0 ? (
        <p className="text-sm text-stone-600 dark:text-stone-300">
          No deadlines yet. Add a deadline so it appears on your dashboard.
        </p>
      ) : (
        <div className="space-y-3">
          {sorted.map((deadline) => {
            const isEditing = editingId === deadline.id;
            const isDeleting = deletingId === deadline.id;
            if (isEditing) {
              return (
                <article
                  key={deadline.id}
                  className="rounded-md border border-stone-300 bg-stone-50 p-3 dark:border-stone-700 dark:bg-stone-950"
                >
                  <h3 className="mb-3 text-sm font-semibold text-stone-900 dark:text-stone-100">
                    Edit {deadline.kind} deadline
                  </h3>
                  <DeadlineForm
                    initial={deadline}
                    userTimeZone={userTimeZone}
                    submitLabel="Save changes"
                    pending={updateMutation.isPending}
                    error={updateMutation.error}
                    onSubmit={(payload) =>
                      updateMutation.mutate({ deadlineId: deadline.id, payload })
                    }
                    onCancel={() => {
                      setEditingId(null);
                      updateMutation.reset();
                    }}
                    idPrefix={`edit-deadline-${deadline.id}`}
                  />
                </article>
              );
            }
            return (
              <article
                key={deadline.id}
                className="space-y-2 rounded-md border border-stone-200 p-3 dark:border-stone-800"
              >
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="min-w-0 flex-1 space-y-1">
                    <p className="text-sm font-semibold text-stone-900 dark:text-stone-100">
                      Kind: {deadline.kind}
                    </p>
                    <DeadlineSummary deadline={deadline} userTimeZone={userTimeZone} showEvidence />
                  </div>
                  <div className="flex flex-col items-end gap-2">
                    <DeadlineBadges deadline={deadline} />
                    <div className="flex items-center gap-1">
                      <button
                        type="button"
                        onClick={() => {
                          updateMutation.reset();
                          deleteMutation.reset();
                          setDeletingId(null);
                          setEditingId(deadline.id);
                        }}
                        className={buttonClass("quiet")}
                        aria-label={`Edit ${deadline.kind} deadline`}
                      >
                        Edit
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          deleteMutation.reset();
                          setEditingId(null);
                          setDeletingId(deadline.id);
                        }}
                        className={buttonClass("quiet")}
                        aria-label={`Remove ${deadline.kind} deadline`}
                      >
                        Remove
                      </button>
                    </div>
                  </div>
                </div>

                {isDeleting ? (
                  <div className="space-y-2 rounded-md border border-red-200 bg-red-50 p-2 dark:border-red-900 dark:bg-red-950">
                    <p className="text-sm text-red-900 dark:text-red-200">
                      Remove this {deadline.kind} deadline? Linked checklist items will stay but no
                      longer have a due date.
                    </p>
                    {deleteMutation.isError ? (
                      <ErrorAlert
                        error={deleteMutation.error}
                        fallback="Could not remove the deadline."
                      />
                    ) : null}
                    <div className="flex flex-wrap gap-2">
                      <button
                        type="button"
                        onClick={() => deleteMutation.mutate(deadline.id)}
                        disabled={deleteMutation.isPending}
                        className={buttonClass("danger")}
                      >
                        {deleteMutation.isPending ? "Removing\u2026" : "Confirm remove"}
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setDeletingId(null);
                          deleteMutation.reset();
                        }}
                        disabled={deleteMutation.isPending}
                        className={buttonClass("secondary")}
                      >
                        Cancel
                      </button>
                    </div>
                  </div>
                ) : null}
              </article>
            );
          })}
        </div>
      )}
    </section>
  );
}
