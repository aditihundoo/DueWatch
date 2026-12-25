import { useEffect, useMemo, useState, type ReactNode } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { ErrorCard, Notice, ServerWakeupBanner, SkeletonBlock } from "../../components/Feedback";
import {
  URGENCY_GROUPS,
  collectTags,
  filterDashboardItems,
  formatZoneLabel,
  groupDashboardItems,
  type DashboardEntry,
  type UrgencyGroupId,
  GroupedDashboard,
} from "../../lib/datetime";
import { ApiError } from "../../lib/api";
import { buttonClass, cardClass, inputClass, labelClass } from "../../lib/styles";
import { OPPORTUNITY_STATUSES, type DashboardItem, type OpportunityStatus } from "../../lib/types";
import { useWakeupNotice } from "../../lib/useWakeup";
import { ME_QUERY_KEY, effectiveUserTimeZone, useMeQuery } from "../auth/useMe";
import { DeadlineBadges, DeadlineSummary } from "./DeadlineDisplay";
import { DASHBOARD_QUERY_KEY, fetchDashboard } from "./trackerApi";
import { STATUS_LABELS } from "./labels";

const GROUP_STYLES: Record<UrgencyGroupId, string> = {
  overdue: "border-l-4 border-l-red-700",
  week: "border-l-4 border-l-amber-600",
  month: "border-l-4 border-l-teal-700",
  later: "border-l-4 border-l-stone-400",
  "now-open": "border-l-4 border-l-teal-700",
};

function DashboardDeadlineRow({
  entry,
  userTimeZone,
}: {
  entry: DashboardEntry;
  userTimeZone: string;
}) {
  const { opportunity, deadline } = entry;
  return (
    <article className={`${cardClass} p-4`}>
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0 flex-1 space-y-1.5">
          <h3 className="text-sm font-semibold text-stone-900 dark:text-stone-100">
            <Link
              to={`/opportunities/${opportunity.id}`}
              className="underline-offset-2 hover:underline"
            >
              {opportunity.title}
            </Link>
          </h3>
          <p className="text-xs text-stone-600 dark:text-stone-400">
            Kind: <strong className="font-semibold">{deadline.kind}</strong>
            {opportunity.organisation ? ` \u00b7 ${opportunity.organisation}` : ""}
          </p>
          <DeadlineSummary deadline={deadline} userTimeZone={userTimeZone} />
        </div>
        <div className="flex flex-wrap items-center gap-2 sm:flex-col sm:items-end">
          <DeadlineBadges deadline={deadline} />
          {deadline.state === "suggested" ? (
            <Link
              to={`/opportunities/${opportunity.id}`}
              className="text-xs font-semibold text-teal-800 underline-offset-2 hover:underline dark:text-teal-300"
            >
              Review {"\u2192"}
            </Link>
          ) : null}
        </div>
      </div>
    </article>
  );
}

function DashboardNoDeadlineRow({ opportunity }: { opportunity: DashboardItem }) {
  return (
    <article
      className={`${cardClass} flex flex-col gap-2 p-4 sm:flex-row sm:items-center sm:justify-between`}
    >
      <div>
        <h3 className="text-sm font-semibold text-stone-900 dark:text-stone-100">
          <Link
            to={`/opportunities/${opportunity.id}`}
            className="underline-offset-2 hover:underline"
          >
            {opportunity.title}
          </Link>
        </h3>
        <p className="mt-0.5 text-xs text-stone-600 dark:text-stone-400">
          {STATUS_LABELS[opportunity.status]}
          {opportunity.organisation ? ` \u00b7 ${opportunity.organisation}` : ""}
          {" \u00b7 "}No deadline added yet {"\u2014"} open to add one.
        </p>
      </div>
      <Link to={`/opportunities/${opportunity.id}`} className={buttonClass("quiet")}>
        Open
      </Link>
    </article>
  );
}

export function DashboardPage({ now }: { now?: Date }) {
  const queryClient = useQueryClient();
  const meQuery = useMeQuery();
  const me = meQuery.data ?? null;
  const userTimeZone = effectiveUserTimeZone(me);

  const dashboardQuery = useQuery({
    queryKey: DASHBOARD_QUERY_KEY,
    queryFn: ({ signal }) => fetchDashboard(signal),
  });

  useEffect(() => {
    if (dashboardQuery.error instanceof ApiError && dashboardQuery.error.status === 401) {
      queryClient.setQueryData(ME_QUERY_KEY, null);
    }
  }, [dashboardQuery.error, queryClient]);

  const [queryText, setQueryText] = useState("");
  const [statusFilter, setStatusFilter] = useState<"all" | OpportunityStatus>("all");
  const [tagFilter, setTagFilter] = useState<"all" | string>("all");

  const wakeup = useWakeupNotice(dashboardQuery.isFetching, dashboardQuery.error);
  const rawItems = dashboardQuery.data?.items;
  const items = useMemo(() => rawItems ?? [], [rawItems]);
  const tags = useMemo(() => collectTags(items), [items]);
  const filtered = useMemo(
    () => filterDashboardItems(items, { query: queryText, status: statusFilter, tag: tagFilter }),
    [items, queryText, statusFilter, tagFilter],
  );
  const grouped = groupDashboardItems(filtered, now ?? new Date()) as GroupedDashboard;
  const hasFilters = queryText.trim() !== "" || statusFilter !== "all" || tagFilter !== "all";

  function clearFilters() {
    setQueryText("");
    setStatusFilter("all");
    setTagFilter("all");
  }

  let content: ReactNode;
  if (dashboardQuery.isPending) {
    content = (
      <div className="space-y-3" aria-busy="true">
        <SkeletonBlock lines={3} />
        <SkeletonBlock lines={2} />
        <SkeletonBlock lines={2} />
      </div>
    );
  } else if (dashboardQuery.isError) {
    content = (
      <ErrorCard
        title="Could not load your dashboard"
        error={dashboardQuery.error}
        fallback="Could not load your dashboard."
        onRetry={() => void dashboardQuery.refetch()}
      />
    );
  } else if (items.length === 0) {
    content = (
      <section className={`${cardClass} space-y-3`} aria-label="Empty dashboard">
        <h2 className="text-base font-semibold text-stone-900 dark:text-stone-100">
          No opportunities yet
        </h2>
        <p className="text-sm text-stone-600 dark:text-stone-300">
          Add your first opportunity to start tracking deadlines and documents.
        </p>
        <div className="flex flex-wrap items-center gap-3">
          <Link to="/opportunities/new" className={buttonClass("primary")}>
            Add your first opportunity
          </Link>
          <Link to="/opportunities/new" className={buttonClass("secondary")}>
            Enter manually
          </Link>
        </div>
      </section>
    );
  } else {
    content = (
      <div className="space-y-5">
        {dashboardQuery.data?.truncated ? (
          <Notice tone="warn">
            Showing the first 200 active opportunities. You have more active opportunities than can
            be shown here; archive older ones to see the rest.
          </Notice>
        ) : null}

        <section
          aria-label="Search and filters"
          className={`${cardClass} grid gap-3 sm:grid-cols-[minmax(0,1fr)_auto_auto_auto] sm:items-end`}
        >
          <div>
            <label htmlFor="dashboard-search" className={labelClass}>
              Search opportunities
            </label>
            <input
              id="dashboard-search"
              type="search"
              value={queryText}
              onChange={(event) => setQueryText(event.target.value)}
              placeholder={"Search opportunities, tags\u2026"}
              className={inputClass}
            />
          </div>
          <div>
            <label htmlFor="dashboard-status" className={labelClass}>
              Status
            </label>
            <select
              id="dashboard-status"
              value={statusFilter}
              onChange={(event) => setStatusFilter(event.target.value as "all" | OpportunityStatus)}
              className={inputClass}
            >
              <option value="all">Any status</option>
              {OPPORTUNITY_STATUSES.map((status) => (
                <option key={status} value={status}>
                  {STATUS_LABELS[status]}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="dashboard-tag" className={labelClass}>
              Tag
            </label>
            <select
              id="dashboard-tag"
              value={tagFilter}
              onChange={(event) => setTagFilter(event.target.value)}
              className={inputClass}
            >
              <option value="all">Any tag</option>
              {tags.map((tag) => (
                <option key={tag} value={tag}>
                  {tag}
                </option>
              ))}
            </select>
          </div>
          <button
            type="button"
            onClick={clearFilters}
            disabled={!hasFilters}
            className={buttonClass("secondary")}
          >
            Clear filters
          </button>
        </section>

        {filtered.length === 0 ? (
          <section className={`${cardClass} space-y-3`} aria-live="polite">
            <p className="text-sm text-stone-700 dark:text-stone-300">
              No deadlines match these filters
            </p>
            <button type="button" onClick={clearFilters} className={buttonClass("secondary")}>
              Clear filters
            </button>
          </section>
        ) : (
          <div className="space-y-5">
            {URGENCY_GROUPS.map((group) => {
              const entries = grouped.groups[group.id];
              if (entries.length === 0) {
                return null;
              }
              return (
                <section
                  key={group.id}
                  aria-labelledby={`group-${group.id}-heading`}
                  className="space-y-2"
                >
                  <div
                    className={`flex items-center justify-between rounded-md border border-stone-200 bg-stone-100/70 px-3 py-2 dark:border-stone-800 dark:bg-stone-900/60 ${GROUP_STYLES[group.id]}`}
                  >
                    <h2
                      id={`group-${group.id}-heading`}
                      className="text-sm font-semibold text-stone-900 dark:text-stone-100"
                    >
                      {group.label}
                    </h2>
                    <span
                      aria-label={`${entries.length} ${entries.length === 1 ? "deadline" : "deadlines"}`}
                      className="rounded-md border border-stone-300 bg-white px-2 py-0.5 text-xs font-semibold text-stone-700 dark:border-stone-700 dark:bg-stone-900 dark:text-stone-200"
                    >
                      {entries.length}
                    </span>
                  </div>
                  <div className="space-y-2">
                    {entries.map((entry) => (
                      <DashboardDeadlineRow
                        key={`${entry.opportunity.id}-${entry.deadline.id}`}
                        entry={entry}
                        userTimeZone={userTimeZone}
                      />
                    ))}
                  </div>
                </section>
              );
            })}
            {(grouped.nowOpenEntries?.length ?? 0) > 0 ? (
              <section
                key="now-open"
                aria-labelledby="group-now-open-heading"
                className="space-y-2"
              >
                <div className="flex items-center justify-between rounded-md border border-teal-200 bg-teal-50 px-3 py-2 dark:border-teal-800 dark:bg-teal-950/60">
                  <h2
                    id="group-now-open-heading"
                    className="text-sm font-semibold text-stone-900 dark:text-stone-100"
                  >
                    Now open
                  </h2>
                  <span
                    aria-label={`${grouped.nowOpenEntries?.length ?? 0} ${(grouped.nowOpenEntries?.length ?? 0) === 1 ? "deadline" : "deadlines"}`}
                    className="rounded-md border border-teal-300 bg-teal-100 px-2 py-0.5 text-xs font-semibold text-teal-900 dark:border-teal-800 dark:bg-teal-950 dark:text-teal-200"
                  >
                    {grouped.nowOpenEntries?.length ?? 0}
                  </span>
                </div>
                <div className="space-y-2">
                  {(grouped.nowOpenEntries ?? []).map((entry) => (
                    <DashboardDeadlineRow
                      key={`${entry.opportunity.id}-${entry.deadline.id}`}
                      entry={entry}
                      userTimeZone={userTimeZone}
                    />
                  ))}
                </div>
              </section>
            ) : null}
            {grouped.noDeadlines.length > 0 ? (
              <section aria-labelledby="group-none-heading" className="space-y-2">
                <div className="flex items-center justify-between rounded-md border border-stone-200 bg-stone-100/70 px-3 py-2 dark:border-stone-800 dark:bg-stone-900/60">
                  <h2
                    id="group-none-heading"
                    className="text-sm font-semibold text-stone-900 dark:text-stone-100"
                  >
                    No deadlines yet
                  </h2>
                  <span className="rounded-md border border-stone-300 bg-white px-2 py-0.5 text-xs font-semibold text-stone-700 dark:border-stone-700 dark:bg-stone-900 dark:text-stone-200">
                    {grouped.noDeadlines.length}
                  </span>
                </div>
                <div className="space-y-2">
                  {grouped.noDeadlines.map((opportunity) => (
                    <DashboardNoDeadlineRow key={opportunity.id} opportunity={opportunity} />
                  ))}
                </div>
              </section>
            ) : null}
          </div>
        )}
      </div>
    );
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="space-y-1">
          <h1 className="text-2xl font-semibold tracking-tight text-stone-900 dark:text-stone-50">
            Dashboard
          </h1>
          <p className="text-xs text-stone-600 dark:text-stone-400">
            Your time zone:{" "}
            <strong className="font-semibold text-stone-800 dark:text-stone-200">
              {formatZoneLabel(userTimeZone, now ?? new Date())}
            </strong>
            {me?.time_zone ? null : " (browser default)"} {"\u00b7"}{" "}
            <Link to="/settings" className="underline underline-offset-2">
              Change time zone
            </Link>
          </p>
        </div>
        <Link to="/opportunities/new" className={buttonClass("primary")}>
          + Add opportunity
        </Link>
      </div>

      {!me?.time_zone ? (
        <Notice>
          Set your time zone in{" "}
          <Link to="/settings" className="font-semibold underline underline-offset-2">
            Settings
          </Link>{" "}
          so deadlines are shown in your local time.
        </Notice>
      ) : null}

      <ServerWakeupBanner show={wakeup} />
      {content}
    </div>
  );
}
