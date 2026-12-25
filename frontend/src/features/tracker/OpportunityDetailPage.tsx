import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, Navigate, useNavigate, useParams } from "react-router-dom";
import {
  ErrorAlert,
  ErrorCard,
  ServerWakeupBanner,
  SkeletonBlock,
} from "../../components/Feedback";
import { ApiError } from "../../lib/api";
import { formatZoneLabel } from "../../lib/datetime";
import { buttonClass, cardClass, helperClass, panelTitleClass } from "../../lib/styles";
import { useWakeupNotice } from "../../lib/useWakeup";
import { ME_QUERY_KEY, effectiveUserTimeZone, useMeQuery } from "../auth/useMe";
import { DeadlineSection } from "./DeadlineSection";
import { DocumentsSection } from "./DocumentsSection";
import { STATUS_BADGE_CLASSES, STATUS_LABELS } from "./labels";
import {
  DASHBOARD_QUERY_KEY,
  archiveOpportunity,
  deadlinesQueryKey,
  documentsQueryKey,
  fetchAllDeadlines,
  fetchOpportunity,
  opportunityQueryKey,
} from "./trackerApi";

function isHttpUrl(value: string): boolean {
  return /^https?:\/\//i.test(value);
}

function OpportunityDetailContent({ opportunityId }: { opportunityId: string }) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const meQuery = useMeQuery();
  const userTimeZone = effectiveUserTimeZone(meQuery.data);
  const [confirmArchive, setConfirmArchive] = useState(false);

  const opportunityQuery = useQuery({
    queryKey: opportunityQueryKey(opportunityId),
    queryFn: ({ signal }) => fetchOpportunity(opportunityId, signal),
  });
  const deadlinesQuery = useQuery({
    queryKey: deadlinesQueryKey(opportunityId),
    queryFn: ({ signal }) => fetchAllDeadlines(opportunityId, signal),
  });

  useEffect(() => {
    if (opportunityQuery.error instanceof ApiError && opportunityQuery.error.status === 401) {
      queryClient.setQueryData(ME_QUERY_KEY, null);
    }
  }, [opportunityQuery.error, queryClient]);

  const archiveMutation = useMutation({
    mutationFn: () => archiveOpportunity(opportunityId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: DASHBOARD_QUERY_KEY });
      queryClient.removeQueries({ queryKey: deadlinesQueryKey(opportunityId) });
      queryClient.removeQueries({ queryKey: documentsQueryKey(opportunityId) });
      queryClient.removeQueries({ queryKey: opportunityQueryKey(opportunityId) });
      navigate("/", { replace: true });
    },
  });
  const archiveWakeup = useWakeupNotice(archiveMutation.isPending, archiveMutation.error);

  if (opportunityQuery.isPending) {
    return (
      <div className="space-y-4" aria-busy="true">
        <SkeletonBlock lines={2} />
        <SkeletonBlock lines={4} />
        <SkeletonBlock lines={3} />
      </div>
    );
  }

  if (opportunityQuery.isError) {
    return (
      <div className="space-y-4">
        <Link to="/" className="text-sm font-medium text-teal-800 dark:text-teal-300">
          {"\u2190"} Dashboard
        </Link>
        <ErrorCard
          title="Could not load this opportunity"
          error={opportunityQuery.error}
          fallback="Could not load this opportunity."
          onRetry={() => void opportunityQuery.refetch()}
        />
      </div>
    );
  }

  const opportunity = opportunityQuery.data;
  const deadlines = deadlinesQuery.data ?? [];

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="space-y-1">
          <Link
            to="/"
            className="text-sm font-medium text-teal-800 underline-offset-2 hover:underline dark:text-teal-300"
          >
            {"\u2190"} Dashboard
          </Link>
          <h1 className="text-2xl font-semibold tracking-tight text-stone-900 dark:text-stone-50">
            {opportunity.title}
          </h1>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Link to={`/opportunities/${opportunity.id}/edit`} className={buttonClass("secondary")}>
            Edit
          </Link>
          <button
            type="button"
            onClick={() => {
              archiveMutation.reset();
              setConfirmArchive(true);
            }}
            disabled={archiveMutation.isPending}
            className={buttonClass("secondary")}
          >
            Archive
          </button>
        </div>
      </div>

      <ServerWakeupBanner show={archiveWakeup} />

      {confirmArchive ? (
        <section
          aria-label="Archive confirmation"
          className="space-y-3 rounded-lg border border-amber-300 bg-amber-50 p-4 dark:border-amber-800 dark:bg-amber-950"
        >
          <p className="text-sm text-amber-950 dark:text-amber-100">
            Archive {"\u201c"}
            {opportunity.title}
            {"\u201d"}? It will disappear from your dashboard and will not be deleted.
          </p>
          {archiveMutation.isError ? (
            <ErrorAlert
              error={archiveMutation.error}
              fallback="Could not archive this opportunity."
            />
          ) : null}
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => archiveMutation.mutate()}
              disabled={archiveMutation.isPending}
              className={buttonClass("danger")}
            >
              {archiveMutation.isPending ? "Archiving\u2026" : "Confirm archive"}
            </button>
            <button
              type="button"
              onClick={() => {
                setConfirmArchive(false);
                archiveMutation.reset();
              }}
              disabled={archiveMutation.isPending}
              className={buttonClass("secondary")}
            >
              Cancel
            </button>
          </div>
        </section>
      ) : null}

      <section className={`${cardClass} space-y-2`} aria-label="Opportunity summary">
        <div className="flex flex-wrap items-center gap-2">
          <span
            className={`inline-flex items-center rounded-md border px-2.5 py-0.5 text-xs font-semibold ${STATUS_BADGE_CLASSES[opportunity.status]}`}
          >
            {STATUS_LABELS[opportunity.status]}
          </span>
          {opportunity.type ? (
            <span className="text-sm text-stone-600 dark:text-stone-400">{opportunity.type}</span>
          ) : null}
          {opportunity.tags.map((tag) => (
            <span
              key={tag}
              className="inline-flex items-center rounded-md border border-stone-300 bg-stone-50 px-2 py-0.5 text-[11px] font-semibold uppercase tracking-wide text-stone-700 dark:border-stone-700 dark:bg-stone-800 dark:text-stone-200"
            >
              {tag}
            </span>
          ))}
        </div>
        {opportunity.organisation ? (
          <p className="text-sm text-stone-700 dark:text-stone-300">{opportunity.organisation}</p>
        ) : null}
        <p className={helperClass}>
          Your time zone: {formatZoneLabel(userTimeZone, new Date())}.{" "}
          {opportunity.source_url ? (
            <>
              Source page:{" "}
              {isHttpUrl(opportunity.source_url) ? (
                <a
                  href={opportunity.source_url}
                  target="_blank"
                  rel="noreferrer noopener"
                  className="underline underline-offset-2"
                >
                  {opportunity.source_url}
                </a>
              ) : (
                opportunity.source_url
              )}
            </>
          ) : (
            "No source page recorded."
          )}
        </p>
      </section>

      <DeadlineSection
        opportunityId={opportunity.id}
        deadlines={deadlines}
        userTimeZone={userTimeZone}
        isLoading={deadlinesQuery.isPending}
        error={deadlinesQuery.error}
        onRetry={() => void deadlinesQuery.refetch()}
      />

      <DocumentsSection opportunityId={opportunity.id} deadlines={deadlines} />

      <section aria-labelledby="notes-heading" className={`${cardClass} space-y-2`}>
        <h2 id="notes-heading" className={panelTitleClass}>
          Notes
        </h2>
        {opportunity.notes ? (
          <p className="whitespace-pre-wrap text-sm text-stone-700 dark:text-stone-300">
            {opportunity.notes}
          </p>
        ) : (
          <p className="text-sm text-stone-600 dark:text-stone-300">
            No notes yet. Use Edit to add private notes.
          </p>
        )}
      </section>
    </div>
  );
}

export function OpportunityDetailPage() {
  const { opportunityId } = useParams<{ opportunityId: string }>();
  if (!opportunityId) {
    return <Navigate to="/" replace />;
  }
  return <OpportunityDetailContent opportunityId={opportunityId} />;
}
