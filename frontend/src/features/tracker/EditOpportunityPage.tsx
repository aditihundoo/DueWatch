import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link, Navigate, useNavigate, useParams } from "react-router-dom";
import {
  ErrorAlert,
  ErrorCard,
  ServerWakeupBanner,
  SkeletonBlock,
} from "../../components/Feedback";
import {
  buttonClass,
  cardClass,
  helperClass,
  inputClass,
  labelClass,
  panelTitleClass,
} from "../../lib/styles";
import { OPPORTUNITY_STATUSES, type Opportunity, type OpportunityStatus } from "../../lib/types";
import { useWakeupNotice } from "../../lib/useWakeup";
import { STATUS_LABELS } from "./labels";
import {
  DASHBOARD_QUERY_KEY,
  emptyToNull,
  fetchOpportunity,
  opportunityQueryKey,
  parseTagsInput,
  tagsToInput,
  updateOpportunity,
  type OpportunityFieldsPayload,
} from "./trackerApi";

function EditOpportunityForm({ opportunity }: { opportunity: Opportunity }) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [title, setTitle] = useState(opportunity.title);
  const [organisation, setOrganisation] = useState(opportunity.organisation ?? "");
  const [type, setType] = useState(opportunity.type ?? "");
  const [tagsInput, setTagsInput] = useState(tagsToInput(opportunity.tags));
  const [status, setStatus] = useState<OpportunityStatus>(opportunity.status);
  const [notes, setNotes] = useState(opportunity.notes ?? "");
  const [sourceUrl, setSourceUrl] = useState(opportunity.source_url ?? "");
  const [formError, setFormError] = useState<string | null>(null);

  const mutation = useMutation({
    mutationFn: (payload: OpportunityFieldsPayload) => updateOpportunity(opportunity.id, payload),
    onSuccess: (updated) => {
      queryClient.setQueryData(opportunityQueryKey(opportunity.id), updated);
      void queryClient.invalidateQueries({ queryKey: DASHBOARD_QUERY_KEY });
      navigate(`/opportunities/${opportunity.id}`);
    },
  });
  const wakeup = useWakeupNotice(mutation.isPending, mutation.error);

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmedTitle = title.trim();
    if (!trimmedTitle) {
      setFormError("Enter a title for the opportunity.");
      return;
    }
    setFormError(null);
    mutation.mutate({
      title: trimmedTitle,
      organisation: emptyToNull(organisation),
      type: emptyToNull(type),
      status,
      tags: parseTagsInput(tagsInput),
      notes: emptyToNull(notes),
      source_url: emptyToNull(sourceUrl),
    });
  }

  return (
    <div className="space-y-5">
      <div className="space-y-1">
        <Link
          to={`/opportunities/${opportunity.id}`}
          className="text-sm font-medium text-teal-800 underline-offset-2 hover:underline dark:text-teal-300"
        >
          {"\u2190"} Back to opportunity
        </Link>
        <h1 className="text-2xl font-semibold tracking-tight text-stone-900 dark:text-stone-50">
          Edit opportunity
        </h1>
      </div>

      <ServerWakeupBanner show={wakeup} />

      <form onSubmit={handleSubmit} noValidate className="space-y-5">
        <section className={`${cardClass} space-y-4`} aria-labelledby="edit-details-heading">
          <h2 id="edit-details-heading" className={panelTitleClass}>
            Details
          </h2>
          <div>
            <label htmlFor="edit-opportunity-title" className={labelClass}>
              Opportunity title
            </label>
            <input
              id="edit-opportunity-title"
              type="text"
              value={title}
              onChange={(event) => {
                setTitle(event.target.value);
                if (formError) setFormError(null);
              }}
              className={inputClass}
            />
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            <div>
              <label htmlFor="edit-opportunity-organisation" className={labelClass}>
                Organisation
              </label>
              <input
                id="edit-opportunity-organisation"
                type="text"
                value={organisation}
                onChange={(event) => setOrganisation(event.target.value)}
                className={inputClass}
              />
            </div>
            <div>
              <label htmlFor="edit-opportunity-type" className={labelClass}>
                Type
              </label>
              <input
                id="edit-opportunity-type"
                type="text"
                value={type}
                onChange={(event) => setType(event.target.value)}
                className={inputClass}
              />
            </div>
            <div>
              <label htmlFor="edit-opportunity-tags" className={labelClass}>
                Tags
              </label>
              <input
                id="edit-opportunity-tags"
                type="text"
                value={tagsInput}
                onChange={(event) => setTagsInput(event.target.value)}
                placeholder="comma-separated"
                className={inputClass}
              />
            </div>
            <div>
              <label htmlFor="edit-opportunity-status" className={labelClass}>
                Status
              </label>
              <select
                id="edit-opportunity-status"
                value={status}
                onChange={(event) => setStatus(event.target.value as OpportunityStatus)}
                className={inputClass}
              >
                {OPPORTUNITY_STATUSES.map((value) => (
                  <option key={value} value={value}>
                    {STATUS_LABELS[value]}
                  </option>
                ))}
              </select>
            </div>
          </div>
          <div>
            <label htmlFor="edit-opportunity-notes" className={labelClass}>
              Notes
            </label>
            <textarea
              id="edit-opportunity-notes"
              rows={5}
              value={notes}
              onChange={(event) => setNotes(event.target.value)}
              className={inputClass}
            />
          </div>
          <div>
            <label htmlFor="edit-opportunity-source-url" className={labelClass}>
              Source page URL (optional)
            </label>
            <input
              id="edit-opportunity-source-url"
              type="url"
              value={sourceUrl}
              onChange={(event) => setSourceUrl(event.target.value)}
              className={inputClass}
            />
          </div>

          {formError ? <ErrorAlert error={new Error(formError)} /> : null}
          {mutation.isError ? (
            <ErrorAlert error={mutation.error} fallback="Could not save the opportunity." />
          ) : null}

          <div className="flex flex-wrap items-center gap-3 border-t border-stone-200 pt-4 dark:border-stone-800">
            <button type="submit" disabled={mutation.isPending} className={buttonClass("primary")}>
              {mutation.isPending ? "Saving\u2026" : "Save changes"}
            </button>
            <Link to={`/opportunities/${opportunity.id}`} className={buttonClass("secondary")}>
              Cancel
            </Link>
            <span className={helperClass}>Your entries stay in the form if saving fails.</span>
          </div>
        </section>
      </form>
    </div>
  );
}

function EditOpportunityContent({ opportunityId }: { opportunityId: string }) {
  const query = useQuery({
    queryKey: opportunityQueryKey(opportunityId),
    queryFn: ({ signal }) => fetchOpportunity(opportunityId, signal),
  });

  if (query.isPending) {
    return (
      <div className="space-y-4" aria-busy="true">
        <SkeletonBlock lines={2} />
        <SkeletonBlock lines={5} />
      </div>
    );
  }
  if (query.isError) {
    return (
      <div className="space-y-4">
        <Link
          to="/"
          className="text-sm font-medium text-teal-800 underline-offset-2 hover:underline dark:text-teal-300"
        >
          {"\u2190"} Dashboard
        </Link>
        <ErrorCard
          title="Could not load this opportunity"
          error={query.error}
          fallback="Could not load this opportunity."
          onRetry={() => void query.refetch()}
        />
      </div>
    );
  }
  return <EditOpportunityForm key={query.data.id} opportunity={query.data} />;
}

export function EditOpportunityPage() {
  const { opportunityId } = useParams<{ opportunityId: string }>();
  if (!opportunityId) {
    return <Navigate to="/" replace />;
  }
  return <EditOpportunityContent opportunityId={opportunityId} />;
}
