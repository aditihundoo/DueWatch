import type { DashboardItem, Deadline, DeadlineKind } from "./types";

export const DAY_MS = 86_400_000;

const MONTHS = [
  "Jan",
  "Feb",
  "Mar",
  "Apr",
  "May",
  "Jun",
  "Jul",
  "Aug",
  "Sep",
  "Oct",
  "Nov",
  "Dec",
] as const;

export interface WallDateParts {
  year: number | null;
  month: number;
  day: number;
}

export interface ZonedParts {
  year: number;
  month: number;
  day: number;
  hour: number;
  minute: number;
  second: number;
}

function pad2(value: number): string {
  return String(value).padStart(2, "0");
}

export function daysInMonth(year: number, month: number): number {
  if (month === 2) {
    const leap = year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0);
    return leap ? 29 : 28;
  }
  if ([4, 6, 9, 11].includes(month)) {
    return 30;
  }
  return 31;
}

export function isValidCalendarDate(year: number, month: number, day: number): boolean {
  if (!Number.isInteger(year) || !Number.isInteger(month) || !Number.isInteger(day)) {
    return false;
  }
  if (year < 1 || year > 9999 || month < 1 || month > 12) {
    return false;
  }
  return day >= 1 && day <= daysInMonth(year, month);
}

export function formatWallDate(year: number | null, month: number, day: number): string {
  const monthLabel = MONTHS[month - 1] ?? String(month);
  return year === null ? `${day} ${monthLabel}` : `${day} ${monthLabel} ${year}`;
}

export function formatWallDateKey(year: number, month: number, day: number): string {
  return `${String(year).padStart(4, "0")}-${pad2(month)}-${pad2(day)}`;
}

export function parseDateInput(value: string): { year: number; month: number; day: number } | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value.trim());
  if (!match) {
    return null;
  }
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  if (!isValidCalendarDate(year, month, day)) {
    return null;
  }
  return { year, month, day };
}

export function parseTimeValue(value: string | null | undefined): {
  hour: number;
  minute: number;
} | null {
  if (!value) {
    return null;
  }
  const match = /^(\d{1,2}):(\d{2})(?::\d{2}(?:\.\d+)?)?$/.exec(value.trim());
  if (!match) {
    return null;
  }
  const hour = Number(match[1]);
  const minute = Number(match[2]);
  if (hour < 0 || hour > 23 || minute < 0 || minute > 59) {
    return null;
  }
  return { hour, minute };
}

export function formatTimeInput(value: string | null | undefined): string {
  const parsed = parseTimeValue(value);
  if (!parsed) {
    return "";
  }
  return `${pad2(parsed.hour)}:${pad2(parsed.minute)}`;
}

export function isValidTimeZone(timeZone: string): boolean {
  try {
    new Intl.DateTimeFormat("en-US", { timeZone }).format(new Date(0));
    return true;
  } catch {
    return false;
  }
}

export function getZonedParts(date: Date, timeZone: string): ZonedParts {
  const formatter = new Intl.DateTimeFormat("en-GB", {
    timeZone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hourCycle: "h23",
  });
  const parts = formatter.formatToParts(date);
  const values: Record<string, number> = {};
  for (const part of parts) {
    if (part.type !== "literal") {
      values[part.type] = Number(part.value);
    }
  }
  return {
    year: values.year ?? 0,
    month: values.month ?? 0,
    day: values.day ?? 0,
    hour: values.hour ?? 0,
    minute: values.minute ?? 0,
    second: values.second ?? 0,
  };
}

export function getOffsetMinutes(instant: Date, timeZone: string): number {
  const parts = getZonedParts(instant, timeZone);
  const asUtc = Date.UTC(
    parts.year,
    parts.month - 1,
    parts.day,
    parts.hour,
    parts.minute,
    parts.second,
  );
  const instantSeconds = Math.floor(instant.getTime() / 1000) * 1000;
  return Math.round((asUtc - instantSeconds) / 60_000);
}

export function formatOffset(offsetMinutes: number): string {
  const sign = offsetMinutes < 0 ? "\u2212" : "+";
  const absolute = Math.abs(offsetMinutes);
  const hours = Math.floor(absolute / 60);
  const minutes = absolute % 60;
  return `UTC${sign}${hours}${minutes === 0 ? "" : `:${pad2(minutes)}`}`;
}

export function formatZoneLabel(timeZone: string, instant?: Date): string {
  return instant ? `${timeZone} (${formatOffset(getOffsetMinutes(instant, timeZone))})` : timeZone;
}

export function formatZonePair(timeZone: string, instant: Date): string {
  return `${timeZone}, ${formatOffset(getOffsetMinutes(instant, timeZone))}`;
}

export function parseInstant(value: string | Date | null | undefined): Date | null {
  if (!value) {
    return null;
  }
  const date = value instanceof Date ? value : new Date(value);
  return Number.isNaN(date.getTime()) ? null : date;
}

export function formatDateTimeInZone(
  instant: Date | string,
  timeZone: string,
  options: { time?: boolean; separator?: string } = {},
): string {
  const date = parseInstant(instant);
  if (!date) {
    return "";
  }
  const parts = getZonedParts(date, timeZone);
  const dateText = formatWallDate(parts.year, parts.month, parts.day);
  if (options.time === false) {
    return dateText;
  }
  return `${dateText}${options.separator ?? " \u00b7 "}${pad2(parts.hour)}:${pad2(parts.minute)}`;
}

export function formatInstantInYourTime(
  instant: Date | string,
  userTimeZone: string,
  separator = ", ",
): string {
  const date = parseInstant(instant);
  if (!date) {
    return "";
  }
  const dateTime = formatDateTimeInZone(date, userTimeZone, { separator });
  const zoneLabel = formatZonePair(userTimeZone, date);
  return `${dateTime} your time (${zoneLabel})`;
}

export type WallTimeResolution =
  | { status: "invalid" }
  | { status: "nonexistent" }
  | { status: "ambiguous"; earlier: Date; later: Date }
  | { status: "unique"; instant: Date; offsetMinutes: number };

function wallTimeMs(
  year: number,
  month: number,
  day: number,
  hour: number,
  minute: number,
): number {
  const date = new Date(0);
  date.setUTCFullYear(year, month - 1, day);
  date.setUTCHours(hour, minute, 0, 0);
  return date.getTime();
}

function wallPartsMatch(parts: ZonedParts, wall: ZonedParts): boolean {
  return (
    parts.year === wall.year &&
    parts.month === wall.month &&
    parts.day === wall.day &&
    parts.hour === wall.hour &&
    parts.minute === wall.minute
  );
}

export function resolveWallTime(input: {
  year: number;
  month: number;
  day: number;
  time?: string | null;
  timeZone: string;
}): WallTimeResolution {
  const timeZone = input.timeZone.trim();
  if (!timeZone || !isValidTimeZone(timeZone)) {
    return { status: "invalid" };
  }
  if (!isValidCalendarDate(input.year, input.month, input.day)) {
    return { status: "invalid" };
  }

  let hour = 0;
  let minute = 0;
  if (input.time) {
    const parsed = parseTimeValue(input.time);
    if (!parsed) {
      return { status: "invalid" };
    }
    hour = parsed.hour;
    minute = parsed.minute;
  }

  const wall: ZonedParts = {
    year: input.year,
    month: input.month,
    day: input.day,
    hour,
    minute,
    second: 0,
  };
  const wallMs = wallTimeMs(wall.year, wall.month, wall.day, wall.hour, wall.minute);

  const probeOffsets = new Set<number>();
  for (const deltaMs of [-36 * 3600_000, 0, 36 * 3600_000]) {
    const probe = new Date(wallMs + deltaMs);
    probeOffsets.add(getOffsetMinutes(probe, timeZone));
  }

  const candidates = new Map<number, number>();
  for (const offsetMinutes of probeOffsets) {
    const candidateMs = wallMs - offsetMinutes * 60_000;
    const candidate = new Date(candidateMs);
    if (wallPartsMatch(getZonedParts(candidate, timeZone), wall)) {
      candidates.set(candidateMs, offsetMinutes);
    }
  }

  const sorted = [...candidates.entries()].sort((a, b) => a[0] - b[0]);
  const first = sorted[0];
  if (!first) {
    return { status: "nonexistent" };
  }
  if (sorted.length === 1) {
    return { status: "unique", instant: new Date(first[0]), offsetMinutes: first[1] };
  }
  const last = sorted[sorted.length - 1] ?? first;
  return {
    status: "ambiguous",
    earlier: new Date(first[0]),
    later: new Date(last[0]),
  };
}

export function dateOnlyCutoffText(
  kind: DeadlineKind,
  instant: Date | string,
  userTimeZone: string,
): string {
  const prefix: Record<DeadlineKind, string> = {
    opens: "Opens",
    early: "Submit before",
    final: "Submit before",
    documents: "Documents due before",
    result: "Result expected by",
  };
  return `${prefix[kind]} ${formatInstantInYourTime(instant, userTimeZone, ", ")}`;
}

export function dateOnlyCutoffSentence(deadline: Deadline, userTimeZone: string): string | null {
  const instant = parseInstant(deadline.utc_instant);
  if (!instant) {
    return null;
  }
  return dateOnlyCutoffText(deadline.kind, instant, userTimeZone);
}

export function formatDeadlineSource(deadline: Deadline, instantOverride?: Date | null): string {
  const instant = instantOverride ?? parseInstant(deadline.utc_instant);
  const dateText = formatWallDate(deadline.local_year, deadline.local_month, deadline.local_day);
  const timeText = formatTimeInput(deadline.local_time);
  const zone = deadline.time_zone;
  const zoneLabel = zone
    ? formatZoneLabel(zone, instant ?? undefined)
    : "source time zone unavailable";

  if (timeText) {
    return `Source: ${dateText}, ${timeText} ${zoneLabel}`;
  }
  if (zone) {
    const rule = instant ? ` \u00b7 No time given: treated as start of day (00:00) in ${zone}` : "";
    return `Source date: ${dateText} \u00b7 ${zoneLabel}${rule}`;
  }
  return `Source date: ${dateText} \u00b7 source time zone unavailable`;
}

export type UrgencyGroupId = "overdue" | "week" | "month" | "later" | "now-open";

export const URGENCY_GROUPS: ReadonlyArray<{ id: UrgencyGroupId; label: string }> = [
  { id: "overdue", label: "Overdue" },
  { id: "week", label: "Next 7 days" },
  { id: "month", label: "Next 30 days" },
  { id: "later", label: "Later" },
];

export interface DashboardEntry {
  opportunity: DashboardItem;
  deadline: Deadline;
}

export interface GroupedDashboard {
  groups: Record<UrgencyGroupId, DashboardEntry[]>;
  noDeadlines: DashboardItem[];
  nowOpenEntries: DashboardEntry[] | undefined;
}

export function classifyDeadline(
  utcInstant: string | null,
  now: Date,
  kind: DeadlineKind = "final",
): UrgencyGroupId {
  const instant = parseInstant(utcInstant);
  if (!instant) {
    return "later";
  }
  const diffMs = instant.getTime() - now.getTime();
  if (diffMs < 0) {
    // Past date: "overdue" for most kinds, but "Now open" for opens
    if (kind === "opens") {
      return "now-open" as UrgencyGroupId;
    }
    return "overdue";
  }
  if (diffMs <= 7 * DAY_MS) {
    return "week";
  }
  if (diffMs <= 30 * DAY_MS) {
    return "month";
  }
  return "later";
}

function wallDateSortValue(deadline: Deadline): number {
  return (deadline.local_year ?? 9999) * 10_000 + deadline.local_month * 100 + deadline.local_day;
}

export function compareDeadlines(a: Deadline, b: Deadline): number {
  const aInstant = parseInstant(a.utc_instant);
  const bInstant = parseInstant(b.utc_instant);
  if (aInstant && bInstant) {
    const diff = aInstant.getTime() - bInstant.getTime();
    if (diff !== 0) {
      return diff;
    }
  } else if (aInstant || bInstant) {
    return aInstant ? -1 : 1;
  }
  const wallDiff = wallDateSortValue(a) - wallDateSortValue(b);
  if (wallDiff !== 0) {
    return wallDiff;
  }
  const timeDiff = (formatTimeInput(a.local_time) || "99:99").localeCompare(
    formatTimeInput(b.local_time) || "99:99",
  );
  if (timeDiff !== 0) {
    return timeDiff;
  }
  return a.kind.localeCompare(b.kind);
}

export function sortDeadlines(deadlines: readonly Deadline[]): Deadline[] {
  return [...deadlines].sort(compareDeadlines);
}

export function groupDashboardItems(
  items: readonly DashboardItem[],
  now: Date = new Date(),
): GroupedDashboard {
  const groups: Record<UrgencyGroupId, DashboardEntry[]> = {
    overdue: [],
    week: [],
    month: [],
    later: [],
    "now-open": [],
  };
  const noDeadlines: DashboardItem[] = [];
  const nowOpenIds = new Set<string>();

  for (const opportunity of items) {
    if (opportunity.deadlines.length === 0) {
      noDeadlines.push(opportunity);
      continue;
    }
    for (const deadline of opportunity.deadlines) {
      const group = classifyDeadline(deadline.utc_instant, now, deadline.kind);
      if (group === "now-open") {
        nowOpenIds.add(deadline.id);
      } else {
        groups[group].push({ opportunity, deadline });
      }
    }
  }

  // Gather now-open entries
  const nowOpenEntries: DashboardEntry[] = [];
  for (const opportunity of items) {
    for (const deadline of opportunity.deadlines) {
      if (nowOpenIds.has(deadline.id)) {
        nowOpenEntries.push({ opportunity, deadline });
      }
    }
  }

  const compareEntries = (a: DashboardEntry, b: DashboardEntry): number => {
    const deadlineDiff = compareDeadlines(a.deadline, b.deadline);
    if (deadlineDiff !== 0) {
      return deadlineDiff;
    }
    const titleDiff = a.opportunity.title.localeCompare(b.opportunity.title);
    if (titleDiff !== 0) {
      return titleDiff;
    }
    return a.deadline.id.localeCompare(b.deadline.id);
  };

  for (const entries of Object.values(groups)) {
    entries.sort(compareEntries);
  }
  noDeadlines.sort((a, b) => a.title.localeCompare(b.title));
  return {
    groups,
    noDeadlines,
    nowOpenEntries: nowOpenEntries.length > 0 ? nowOpenEntries : undefined,
  };
}

export interface DashboardFilters {
  query: string;
  status: "all" | DashboardItem["status"];
  tag: "all" | string;
}

export function filterDashboardItems(
  items: readonly DashboardItem[],
  filters: DashboardFilters,
): DashboardItem[] {
  const query = filters.query.trim().toLowerCase();
  return items.filter((item) => {
    if (filters.status !== "all" && item.status !== filters.status) {
      return false;
    }
    if (filters.tag !== "all" && !item.tags.includes(filters.tag)) {
      return false;
    }
    if (!query) {
      return true;
    }
    const haystack = [item.title, item.organisation ?? "", item.type ?? "", ...item.tags]
      .join(" ")
      .toLowerCase();
    return haystack.includes(query);
  });
}

export function collectTags(items: readonly DashboardItem[]): string[] {
  const tags = new Set<string>();
  for (const item of items) {
    for (const tag of item.tags) {
      tags.add(tag);
    }
  }
  return [...tags].sort((a, b) => a.localeCompare(b));
}
