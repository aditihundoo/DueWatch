import { describe, expect, it } from "vitest";
import type { Deadline } from "../../lib/types";
import {
  deadlineToDraft,
  emptyDeadlineDraft,
  evaluateDeadlineDraft,
  type DeadlineDraft,
} from "./deadlineDraft";

function existingDeadline(overrides: Partial<Deadline> = {}): Deadline {
  return {
    id: "deadline-1",
    opportunity_id: "opp-1",
    kind: "final",
    local_year: 2026,
    local_month: 11,
    local_day: 1,
    local_time: "01:30:00",
    time_zone: "America/New_York",
    utc_instant: "2026-11-01T06:30:00Z",
    state: "confirmed",
    source_snippet: "Extracted from page",
    created_at: "2026-10-01T00:00:00Z",
    updated_at: "2026-10-01T00:00:00Z",
    requires_time_zone_confirmation: false,
    ...overrides,
  };
}

describe("deadline form evaluation", () => {
  it("builds a confirmed date-only payload with 00:00 source-zone cutoff and no time", () => {
    const draft: DeadlineDraft = {
      ...emptyDeadlineDraft("final"),
      date: "2032-02-10",
      time: "",
      timeZone: "Europe/London",
    };
    const evaluation = evaluateDeadlineDraft(draft);
    expect(evaluation.errors).toEqual([]);
    expect(evaluation.dateOnly).toBe(true);
    expect(evaluation.utc?.toISOString()).toBe("2032-02-10T00:00:00.000Z");
    expect(evaluation.payload).toEqual({
      kind: "final",
      local_year: 2032,
      local_month: 2,
      local_day: 10,
      local_time: null,
      time_zone: "Europe/London",
      state: "confirmed",
      source_snippet: "Entered manually",
    });
  });

  it("requires an explicit earlier or later choice for an ambiguous new deadline", () => {
    const draft: DeadlineDraft = {
      ...emptyDeadlineDraft("final"),
      date: "2026-11-01",
      time: "01:30",
      timeZone: "America/New_York",
    };
    const unset = evaluateDeadlineDraft(draft);
    expect(unset.payload).toBeNull();
    expect(unset.errors.join(" ")).toMatch(/occurs twice/);

    const earlier = evaluateDeadlineDraft({ ...draft, disambiguation: "earlier" });
    expect(earlier.errors).toEqual([]);
    expect(earlier.utc?.toISOString()).toBe("2026-11-01T05:30:00.000Z");
    expect(earlier.payload?.time_disambiguation).toBe("earlier");

    const later = evaluateDeadlineDraft({ ...draft, disambiguation: "later" });
    expect(later.errors).toEqual([]);
    expect(later.utc?.toISOString()).toBe("2026-11-01T06:30:00.000Z");
    expect(later.payload?.time_disambiguation).toBe("later");
  });

  it("rejects local times skipped by spring-forward DST", () => {
    const draft: DeadlineDraft = {
      ...emptyDeadlineDraft("early"),
      date: "2026-03-08",
      time: "02:30",
      timeZone: "America/New_York",
    };
    const evaluation = evaluateDeadlineDraft(draft);
    expect(evaluation.payload).toBeNull();
    expect(evaluation.resolution).toEqual({ status: "nonexistent" });
    expect(evaluation.errors.join(" ")).toMatch(/does not exist/);
  });

  it("preserves the saved occurrence for an unchanged ambiguous deadline without resending a choice", () => {
    const existing = existingDeadline();
    const draft = deadlineToDraft(existing);
    expect(draft.confirmed).toBe(true);
    expect(draft.disambiguation).toBe("");

    const evaluation = evaluateDeadlineDraft(draft, existing);
    expect(evaluation.errors).toEqual([]);
    expect(evaluation.unchanged).toBe(true);
    expect(evaluation.utc?.toISOString()).toBe("2026-11-01T06:30:00.000Z");
    expect(evaluation.payload?.time_disambiguation).toBeUndefined();
    expect(evaluation.payload?.state).toBe("confirmed");

    const switched = evaluateDeadlineDraft({ ...draft, disambiguation: "earlier" }, existing);
    expect(switched.utc?.toISOString()).toBe("2026-11-01T05:30:00.000Z");
    expect(switched.payload?.time_disambiguation).toBe("earlier");
  });

  it("keeps a suggested deadline suggested when the user has not confirmed it", () => {
    const existing = existingDeadline({
      state: "suggested",
      utc_instant: "2026-11-01T05:30:00Z",
      local_time: null,
      time_zone: "Europe/London",
      local_month: 3,
      local_day: 14,
    });
    const draft = deadlineToDraft(existing);
    expect(draft.confirmed).toBe(false);
    const evaluation = evaluateDeadlineDraft(draft, existing);
    expect(evaluation.errors).toEqual([]);
    expect(evaluation.payload?.state).toBe("suggested");
    expect(evaluation.payload?.source_snippet).toBe("Extracted from page");
  });

  it("validates missing dates, bad times and invalid source time zones", () => {
    const evaluation = evaluateDeadlineDraft({
      ...emptyDeadlineDraft("final"),
      date: "",
      time: "25:00",
      timeZone: "Mars/Olympus_Mons",
    });
    expect(evaluation.payload).toBeNull();
    expect(evaluation.errors).toHaveLength(3);
  });
});
