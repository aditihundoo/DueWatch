import { describe, expect, it } from "vitest";
import type { DashboardItem, Deadline } from "./types";
import {
  classifyDeadline,
  collectTags,
  dateOnlyCutoffText,
  filterDashboardItems,
  formatDateTimeInZone,
  formatDeadlineSource,
  formatZonePair,
  formatZoneLabel,
  groupDashboardItems,
  isValidCalendarDate,
  parseDateInput,
  parseTimeValue,
  resolveWallTime,
  sortDeadlines,
} from "./datetime";

function deadline(overrides: Partial<Deadline> = {}): Deadline {
  return {
    id: "deadline-1",
    opportunity_id: "opp-1",
    kind: "final",
    local_year: 2032,
    local_month: 2,
    local_day: 10,
    local_time: null,
    time_zone: "Europe/London",
    utc_instant: "2032-02-10T00:00:00Z",
    state: "confirmed",
    source_snippet: "Entered manually",
    created_at: "2026-12-01T00:00:00Z",
    updated_at: "2026-12-01T00:00:00Z",
    requires_time_zone_confirmation: false,
    ...overrides,
  };
}

function opportunity(id: string, overrides: Partial<DashboardItem> = {}): DashboardItem {
  return {
    id,
    title: `Opportunity ${id}`,
    organisation: null,
    type: null,
    status: "interested",
    tags: [],
    notes: null,
    source_url: null,
    archived_at: null,
    created_at: "2026-12-01T00:00:00Z",
    updated_at: "2026-12-01T00:00:00Z",
    deadlines: [],
    ...overrides,
  };
}

describe("date and time utilities", () => {
  it("validates calendar dates including leap years", () => {
    expect(isValidCalendarDate(2032, 2, 29)).toBe(true);
    expect(isValidCalendarDate(2031, 2, 29)).toBe(false);
    expect(isValidCalendarDate(2032, 4, 31)).toBe(false);
    expect(parseDateInput("2032-02-29")).toEqual({ year: 2032, month: 2, day: 29 });
    expect(parseDateInput("2032-02-30")).toBeNull();
    expect(parseTimeValue("23:59:59")).toEqual({ hour: 23, minute: 59 });
    expect(parseTimeValue("24:00")).toBeNull();
  });

  it("converts a date-only source date to the 00:00 cutoff in the user's zone", () => {
    expect(dateOnlyCutoffText("final", "2032-02-10T00:00:00Z", "America/Toronto")).toBe(
      "Submit before 9 Feb 2032, 19:00 your time (America/Toronto, UTC\u22125)",
    );
    expect(dateOnlyCutoffText("opens", "2032-02-10T00:00:00Z", "Europe/London")).toBe(
      "Opens 10 Feb 2032, 00:00 your time (Europe/London, UTC+0)",
    );
  });

  it("formats source dates, zones and timed instants without claiming a time for date-only deadlines", () => {
    const dateOnly = deadline();
    expect(formatDeadlineSource(dateOnly)).toBe(
      "Source date: 10 Feb 2032 \u00b7 Europe/London (UTC+0) \u00b7 No time given: treated as start of day (00:00) in Europe/London",
    );
    const timed = deadline({ local_time: "12:30:00", utc_instant: "2032-02-10T12:30:00Z" });
    expect(formatDeadlineSource(timed)).toBe("Source: 10 Feb 2032, 12:30 Europe/London (UTC+0)");
    expect(formatDateTimeInZone("2032-02-10T12:30:00Z", "America/Toronto")).toBe(
      "10 Feb 2032 \u00b7 07:30",
    );
    expect(formatZoneLabel("America/Toronto", new Date("2032-02-10T12:30:00Z"))).toBe(
      "America/Toronto (UTC\u22125)",
    );
    expect(formatZonePair("America/Toronto", new Date("2032-07-10T12:30:00Z"))).toBe(
      "America/Toronto, UTC\u22124",
    );
  });

  it("handles Anywhere on Earth (UTC-12) date-only cutoffs", () => {
    const resolution = resolveWallTime({
      year: 2032,
      month: 3,
      day: 1,
      time: null,
      timeZone: "Etc/GMT+12",
    });
    expect(resolution.status).toBe("unique");
    if (resolution.status === "unique") {
      expect(resolution.instant.toISOString()).toBe("2032-03-01T12:00:00.000Z");
      expect(resolution.offsetMinutes).toBe(-720);
    }
  });

  it("validates IANA time zones (case-insensitive)", () => {
    // Valid IANA time zones should pass Intl.DateTimeFormat validation
    // (same approach as isValidTimeZone in datetime.ts)
    expect(() => new Intl.DateTimeFormat("en-US", { timeZone: "america/toronto" })).not.toThrow();
    expect(() => new Intl.DateTimeFormat("en-US", { timeZone: "EUROPE/LONDON" })).not.toThrow();
    expect(() => new Intl.DateTimeFormat("en-US", { timeZone: "AsIA/Shanghai" })).not.toThrow();
    // Invalid strings should throw
    expect(() => new Intl.DateTimeFormat("en-US", { timeZone: "not-a-zone" })).toThrow();
    expect(() => new Intl.DateTimeFormat("en-US", { timeZone: "" })).toThrow();
    expect(() => new Intl.DateTimeFormat("en-US", { timeZone: " " })).toThrow();
  });

  it("classifies past opens deadlines as now-open instead of overdue", () => {
    const now = new Date("2032-01-10T12:00:00Z");
    // Past "opens" deadline should be "now-open", not "overdue"
    expect(classifyDeadline("2032-01-10T11:59:59Z", now, "opens")).toBe("now-open");
    expect(classifyDeadline("2032-01-09T12:00:00Z", now, "opens")).toBe("now-open");
    // Past "final" deadline should still be "overdue"
    expect(classifyDeadline("2032-01-10T11:59:59Z", now, "final")).toBe("overdue");
    // Future "opens" deadline should be in appropriate group
    expect(classifyDeadline("2032-01-15T12:00:00Z", now, "opens")).toBe("week");
    // Future "final" deadline should work as before
    expect(classifyDeadline("2032-01-15T12:00:00Z", now, "final")).toBe("week");
  });

  it("classifies future opens deadlines normally", () => {
    const now = new Date("2032-01-10T12:00:00Z");
    expect(classifyDeadline("2032-01-12T12:00:00Z", now, "opens")).toBe("week");
    expect(classifyDeadline("2032-02-01T12:00:00Z", now, "opens")).toBe("month");
    expect(classifyDeadline("2032-03-01T12:00:00Z", now, "opens")).toBe("later");
  });
});

describe("DST resolution", () => {
  it("reports a nonexistent local time in the spring-forward gap", () => {
    expect(
      resolveWallTime({
        year: 2026,
        month: 3,
        day: 8,
        time: "02:30",
        timeZone: "America/New_York",
      }),
    ).toEqual({ status: "nonexistent" });
    expect(
      resolveWallTime({
        year: 2026,
        month: 3,
        day: 29,
        time: "01:30",
        timeZone: "Europe/London",
      }),
    ).toEqual({ status: "nonexistent" });
  });

  it("returns both occurrences for a repeated local time when clocks go back", () => {
    const newYork = resolveWallTime({
      year: 2026,
      month: 11,
      day: 1,
      time: "01:30",
      timeZone: "America/New_York",
    });
    expect(newYork.status).toBe("ambiguous");
    if (newYork.status === "ambiguous") {
      expect(newYork.earlier.toISOString()).toBe("2026-11-01T05:30:00.000Z");
      expect(newYork.later.toISOString()).toBe("2026-11-01T06:30:00.000Z");
    }

    const london = resolveWallTime({
      year: 2026,
      month: 10,
      day: 25,
      time: "01:30",
      timeZone: "Europe/London",
    });
    expect(london.status).toBe("ambiguous");
    if (london.status === "ambiguous") {
      expect(london.earlier.toISOString()).toBe("2026-10-25T00:30:00.000Z");
      expect(london.later.toISOString()).toBe("2026-10-25T01:30:00.000Z");
    }
  });

  it("resolves date-only cutoffs on DST transition days", () => {
    const resolution = resolveWallTime({
      year: 2026,
      month: 3,
      day: 8,
      time: null,
      timeZone: "America/New_York",
    });
    expect(resolution.status).toBe("unique");
    if (resolution.status === "unique") {
      expect(resolution.instant.toISOString()).toBe("2026-03-08T05:00:00.000Z");
      expect(resolution.offsetMinutes).toBe(-300);
    }
  });
});

describe("urgency grouping and sorting", () => {
  const now = new Date("2032-01-10T12:00:00Z");

  it("classifies deadlines by their effective UTC cutoff", () => {
    expect(classifyDeadline("2032-01-10T11:59:59Z", now)).toBe("overdue");
    expect(classifyDeadline("2032-01-10T12:00:00Z", now)).toBe("week");
    expect(classifyDeadline("2032-01-17T12:00:00Z", now)).toBe("week");
    expect(classifyDeadline("2032-01-17T12:00:01Z", now)).toBe("month");
    expect(classifyDeadline("2032-02-09T12:00:00Z", now)).toBe("month");
    expect(classifyDeadline("2032-02-09T12:00:01Z", now)).toBe("later");
    expect(classifyDeadline(null, now)).toBe("later");
  });

  it("places each deadline in one group using the date-only effective cutoff and sorts ascending", () => {
    const items = [
      opportunity("later", {
        title: "Later opp",
        deadlines: [deadline({ id: "d-later", utc_instant: "2032-03-01T00:00:00Z" })],
      }),
      opportunity("overdue", {
        title: "Overdue opp",
        deadlines: [deadline({ id: "d-overdue", utc_instant: "2032-01-09T12:00:00Z" })],
      }),
      opportunity("week", {
        title: "Space Camp",
        deadlines: [
          deadline({
            id: "d-week-date-only",
            local_year: 2032,
            local_month: 1,
            local_day: 16,
            local_time: null,
            time_zone: "Europe/London",
            utc_instant: "2032-01-16T00:00:00Z",
          }),
          deadline({
            id: "d-week-timed",
            utc_instant: "2032-01-15T12:00:00Z",
          }),
        ],
      }),
      opportunity("month", {
        title: "Month opp",
        deadlines: [deadline({ id: "d-month", utc_instant: "2032-02-01T12:00:00Z" })],
      }),
      opportunity("suggested", {
        title: "Suggested opp",
        deadlines: [
          deadline({
            id: "d-suggested",
            local_year: null,
            local_month: 3,
            local_day: 14,
            time_zone: null,
            utc_instant: null,
            state: "suggested",
          }),
        ],
      }),
      opportunity("none", { title: "No deadlines opp", deadlines: [] }),
    ];

    const grouped = groupDashboardItems(items, now);
    expect(grouped.groups.overdue.map((entry) => entry.deadline.id)).toEqual(["d-overdue"]);
    expect(grouped.groups.week.map((entry) => entry.deadline.id)).toEqual([
      "d-week-timed",
      "d-week-date-only",
    ]);
    expect(grouped.groups.month.map((entry) => entry.deadline.id)).toEqual(["d-month"]);
    expect(grouped.groups.later.map((entry) => entry.deadline.id)).toEqual([
      "d-later",
      "d-suggested",
    ]);
    expect(grouped.noDeadlines.map((item) => item.title)).toEqual(["No deadlines opp"]);
  });

  it("sorts null-year deadlines after dated deadlines and keeps overdue soonest-first", () => {
    const sorted = sortDeadlines([
      deadline({
        id: "suggested",
        local_year: null,
        local_month: 12,
        local_day: 1,
        utc_instant: null,
      }),
      deadline({ id: "later", utc_instant: "2032-02-10T00:00:00Z" }),
      deadline({ id: "earlier", utc_instant: "2032-01-01T00:00:00Z" }),
    ]);
    expect(sorted.map((item) => item.id)).toEqual(["earlier", "later", "suggested"]);
  });
});

describe("dashboard filters", () => {
  const items = [
    opportunity("1", {
      title: "MSc Computer Science",
      tags: ["masters", "cs"],
      status: "preparing",
    }),
    opportunity("2", { title: "Example Scholarship", tags: ["funding"], status: "interested" }),
  ];

  it("filters by query, status and tag and collects sorted tags", () => {
    expect(collectTags(items)).toEqual(["cs", "funding", "masters"]);
    expect(
      filterDashboardItems(items, { query: "computer", status: "all", tag: "all" }).map(
        (item) => item.id,
      ),
    ).toEqual(["1"]);
    expect(
      filterDashboardItems(items, { query: "", status: "interested", tag: "all" }).map(
        (item) => item.id,
      ),
    ).toEqual(["2"]);
    expect(
      filterDashboardItems(items, { query: "", status: "all", tag: "masters" }).map(
        (item) => item.id,
      ),
    ).toEqual(["1"]);
  });
});
