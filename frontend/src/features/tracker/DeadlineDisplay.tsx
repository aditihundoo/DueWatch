import {
  dateOnlyCutoffSentence,
  formatDateTimeInZone,
  formatDeadlineSource,
  formatInstantInYourTime,
  formatWallDate,
  formatZoneLabel,
  formatZonePair,
  parseInstant,
  formatTimeInput,
} from "../../lib/datetime";
import { normalizeTimeZone } from "../../lib/timeZones";
import { confirmedBadgeClass, dateOnlyBadgeClass, suggestedBadgeClass } from "../../lib/styles";
import type { Deadline } from "../../lib/types";

function sourceZonePart(deadline: Deadline, instant: Date | null): string | null {
  if (!deadline.time_zone) {
    return null;
  }
  const zone = normalizeTimeZone(deadline.time_zone);
  if (instant) {
    return formatZoneLabel(zone, instant);
  }
  return zone;
}

export function DeadlineBadges({ deadline }: { deadline: Deadline }) {
  const dateOnly = deadline.local_time === null;
  return (
    <span className="flex flex-wrap items-center gap-1.5">
      {deadline.state === "confirmed" ? (
        <span className={confirmedBadgeClass}>{"\u2713"} CONFIRMED</span>
      ) : (
        <span className={suggestedBadgeClass}>? SUGGESTED</span>
      )}
      {dateOnly ? <span className={dateOnlyBadgeClass}>DATE ONLY {"\u2014"} NO TIME</span> : null}
      {deadline.requires_time_zone_confirmation ? (
        <span className={suggestedBadgeClass}>ANYWHERE ON EARTH {"\u2014"} CONFIRM</span>
      ) : null}
    </span>
  );
}

export function DeadlinePrimary({
  deadline,
  userTimeZone,
}: {
  deadline: Deadline;
  userTimeZone: string;
}) {
  const instant = parseInstant(deadline.utc_instant);
  const dateOnly = deadline.local_time === null;

  if (instant && !dateOnly) {
    const dateTime = formatDateTimeInZone(instant, userTimeZone, { separator: " \u00b7 " });
    const zoneLabel = formatZonePair(userTimeZone, instant);
    return (
      <span className="block text-sm text-stone-900 dark:text-stone-100">
        <span className="font-medium">{dateTime}</span>{" "}
        <span className="text-stone-600 dark:text-stone-400">your time ({zoneLabel})</span>
      </span>
    );
  }

  if (instant && dateOnly) {
    return (
      <span className="block text-sm font-medium text-stone-900 dark:text-stone-100">
        {formatWallDate(deadline.local_year, deadline.local_month, deadline.local_day)}
      </span>
    );
  }

  const sourceDate = formatWallDate(deadline.local_year, deadline.local_month, deadline.local_day);
  const sourceTime = formatTimeInput(deadline.local_time);
  const zone = sourceZonePart(deadline, null);
  return (
    <span className="block text-sm text-stone-900 dark:text-stone-100">
      <span className="font-medium">
        {sourceDate}
        {sourceTime ? ` \u00b7 ${sourceTime}` : ""}
      </span>
      {zone ? <span className="text-stone-600 dark:text-stone-400"> {zone}</span> : null}
      {!instant ? (
        <span className="block text-xs text-amber-900 dark:text-amber-200">
          {deadline.state === "suggested"
            ? "Awaiting your confirmation"
            : deadline.kind === "opens"
              ? "Opens in your time zone unavailable — date or source time zone missing"
              : "Deadline time unavailable — date or source time zone missing"}
        </span>
      ) : null}
    </span>
  );
}

export function DeadlineSourceMeta({ deadline }: { deadline: Deadline }) {
  const instant = parseInstant(deadline.utc_instant);
  const sourceText = formatDeadlineSource(deadline, instant);
  return (
    <span className="block text-xs leading-relaxed text-stone-600 dark:text-stone-400">
      {sourceText}
    </span>
  );
}

export function DeadlineCutoff({
  deadline,
  userTimeZone,
}: {
  deadline: Deadline;
  userTimeZone: string;
}) {
  if (deadline.local_time !== null || !deadline.utc_instant) {
    return null;
  }
  const isOpens = deadline.kind === "opens";
  const sentence = isOpens
    ? formatInstantInYourTime(deadline.utc_instant, userTimeZone, ", ")
    : dateOnlyCutoffSentence(deadline, userTimeZone);
  if (!sentence) {
    return null;
  }
  return (
    <span className="block rounded-md border border-stone-200 bg-stone-50 px-2.5 py-1.5 text-xs text-stone-800 dark:border-stone-700 dark:bg-stone-950 dark:text-stone-200">
      <span className="block text-[10px] font-semibold uppercase tracking-wide text-stone-600 dark:text-stone-400">
        {isOpens ? "Opens in your time zone" : "In your time zone"}
      </span>
      {sentence}
    </span>
  );
}

export function DeadlineSummary({
  deadline,
  userTimeZone,
  showEvidence = false,
}: {
  deadline: Deadline;
  userTimeZone: string;
  showEvidence?: boolean;
}) {
  const zoneLabel = deadline.time_zone
    ? formatZoneLabel(deadline.time_zone, parseInstant(deadline.utc_instant) ?? undefined)
    : "source time zone unavailable";
  return (
    <div className="space-y-1.5">
      <DeadlinePrimary deadline={deadline} userTimeZone={userTimeZone} />
      <DeadlineSourceMeta deadline={deadline} />
      <DeadlineCutoff deadline={deadline} userTimeZone={userTimeZone} />
      {deadline.requires_time_zone_confirmation ? (
        <span className="block text-xs font-medium text-amber-900 dark:text-amber-200">
          Anywhere on Earth ({zoneLabel}) needs your confirmation.
        </span>
      ) : null}
      {showEvidence && deadline.source_snippet ? (
        <span className="block text-xs leading-relaxed text-stone-600 dark:text-stone-400">
          Evidence: {"\u201c"}
          {deadline.source_snippet}
          {"\u201d"}
        </span>
      ) : null}
    </div>
  );
}
