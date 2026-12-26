import {
  formatTimeInput,
  formatWallDateKey,
  isValidTimeZone,
  parseDateInput,
  parseInstant,
  parseTimeValue,
  resolveWallTime,
  type WallTimeResolution,
} from "../../lib/datetime";
import { normalizeTimeZone } from "../../lib/timeZones";
import type { Deadline, DeadlineKind, TimeDisambiguation } from "../../lib/types";
import type { DeadlinePayload } from "./trackerApi";

export interface DeadlineDraft {
  kind: DeadlineKind;
  date: string;
  time: string;
  timeZone: string;
  confirmed: boolean;
  disambiguation: "" | TimeDisambiguation;
  sourceSnippet: string | null;
}

export function emptyDeadlineDraft(kind: DeadlineKind = "final"): DeadlineDraft {
  return {
    kind,
    date: "",
    time: "",
    timeZone: "",
    confirmed: true,
    disambiguation: "",
    sourceSnippet: null,
  };
}

export function deadlineToDraft(deadline: Deadline): DeadlineDraft {
  return {
    kind: deadline.kind,
    date:
      deadline.local_year === null
        ? ""
        : formatWallDateKey(deadline.local_year, deadline.local_month, deadline.local_day),
    time: formatTimeInput(deadline.local_time),
    timeZone: normalizeTimeZone(deadline.time_zone ?? ""),
    confirmed: deadline.state === "confirmed",
    disambiguation: "",
    sourceSnippet: deadline.source_snippet,
  };
}

export interface DeadlineEvaluation {
  errors: string[];
  payload: DeadlinePayload | null;
  resolution: WallTimeResolution | null;
  utc: Date | null;
  dateOnly: boolean;
  unchanged: boolean;
}

export function evaluateDeadlineDraft(
  draft: DeadlineDraft,
  initial?: Deadline,
): DeadlineEvaluation {
  const errors: string[] = [];
  const dateParts = parseDateInput(draft.date);
  if (!dateParts) {
    errors.push("Choose a valid date.");
  }

  const rawTime = draft.time.trim();
  if (rawTime && !parseTimeValue(rawTime)) {
    errors.push("Enter a valid time or leave it empty for a date-only deadline.");
  }
  const normalizedTime = rawTime ? formatTimeInput(rawTime) : null;

  const zone = normalizeTimeZone(draft.timeZone);
  let zoneValid = false;
  if (!zone) {
    errors.push("Source time zone is required.");
  } else if (!isValidTimeZone(zone)) {
    errors.push("Enter a valid IANA source time zone, such as Europe/London.");
  } else {
    zoneValid = true;
  }

  let resolution: WallTimeResolution | null = null;
  let utc: Date | null = null;
  let unchanged = false;

  if (dateParts && zoneValid && (!rawTime || normalizedTime)) {
    unchanged =
      initial != null &&
      initial.local_year === dateParts.year &&
      initial.local_month === dateParts.month &&
      initial.local_day === dateParts.day &&
      formatTimeInput(initial.local_time) === (normalizedTime ?? "") &&
      normalizeTimeZone(initial.time_zone ?? "") === zone;

    resolution = resolveWallTime({
      year: dateParts.year,
      month: dateParts.month,
      day: dateParts.day,
      time: normalizedTime,
      timeZone: zone,
    });

    if (resolution.status === "nonexistent") {
      errors.push(
        `That local time does not exist in ${zone} because of a daylight-saving change. Choose another time.`,
      );
    } else if (resolution.status === "ambiguous") {
      if (draft.disambiguation) {
        utc = resolution[draft.disambiguation];
      } else if (unchanged && initial?.utc_instant) {
        utc = parseInstant(initial.utc_instant);
        if (!utc) {
          errors.push(
            `That local time occurs twice in ${zone} when clocks go back. Choose the earlier or later occurrence.`,
          );
        }
      } else {
        errors.push(
          `That local time occurs twice in ${zone} when clocks go back. Choose the earlier or later occurrence.`,
        );
      }
    } else if (resolution.status === "unique") {
      utc = resolution.instant;
    } else if (resolution.status === "invalid") {
      errors.push("Enter a valid IANA source time zone, such as Europe/London.");
    }
  }

  const state = initial ? (draft.confirmed ? "confirmed" : "suggested") : "confirmed";
  let payload: DeadlinePayload | null = null;
  if (errors.length === 0 && dateParts && zoneValid) {
    if (state === "confirmed" && !utc) {
      errors.push("A confirmed deadline needs a valid date, time and source time zone.");
    } else {
      payload = {
        kind: draft.kind,
        local_year: dateParts.year,
        local_month: dateParts.month,
        local_day: dateParts.day,
        local_time: normalizedTime,
        time_zone: zone,
        state,
        source_snippet: draft.sourceSnippet ?? "Entered manually",
      };
      if (draft.disambiguation) {
        payload.time_disambiguation = draft.disambiguation;
      }
    }
  }

  return {
    errors,
    payload,
    resolution,
    utc,
    dateOnly: !normalizedTime,
    unchanged,
  };
}
