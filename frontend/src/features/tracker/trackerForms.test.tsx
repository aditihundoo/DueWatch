import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { DashboardItem, Deadline, MeResponse, Opportunity } from "../../lib/types";
import { normalizeTimeZone } from "../../lib/timeZones";
import { browserTimeZone, effectiveUserTimeZone } from "../auth/useMe";
import { TimeZoneForm } from "../auth/TimeZoneForm";
import { AddOpportunityPage } from "./AddOpportunityPage";
import { DashboardPage } from "./DashboardPage";
import { DeadlineFields } from "./DeadlineFields";
import { DeadlineSummary } from "./DeadlineDisplay";
import { DeadlineSection } from "./DeadlineSection";
import { emptyDeadlineDraft } from "./deadlineDraft";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function requestUrl(input: RequestInfo | URL): string {
  if (typeof input === "string") {
    return input;
  }
  if (input instanceof URL) {
    return input.href;
  }
  return input.url;
}

function requestMethod(input: RequestInfo | URL, init?: RequestInit): string {
  if (init?.method) {
    return init.method;
  }
  if (input instanceof Request) {
    return input.method;
  }
  return "GET";
}

function makeQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  });
}

const testMe: MeResponse = {
  id: "user-1",
  email: "ada@example.test",
  display_name: "Ada Student",
  avatar_url: null,
  time_zone: "Europe/London",
  email_reminders_enabled: true,
};

function makeOpportunity(overrides: Partial<Opportunity> = {}): Opportunity {
  return {
    id: "opp-1",
    title: "MSc Computer Science",
    organisation: "Example University",
    type: "Master's",
    status: "interested",
    tags: [],
    notes: null,
    source_url: null,
    archived_at: null,
    created_at: "2026-12-01T00:00:00Z",
    updated_at: "2026-12-01T00:00:00Z",
    ...overrides,
  };
}

function makeDeadline(overrides: Partial<Deadline> = {}): Deadline {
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

afterEach(() => {
  vi.restoreAllMocks();
});

describe("time zone select forms", () => {
  it("normalizes Asia/Calcutta to Asia/Kolkata in saved values and browser defaults", () => {
    expect(normalizeTimeZone("Asia/Calcutta")).toBe("Asia/Kolkata");
    expect(effectiveUserTimeZone({ ...testMe, time_zone: "Asia/Calcutta" })).toBe("Asia/Kolkata");
    vi.spyOn(Intl, "DateTimeFormat").mockImplementation(
      (() =>
        ({
          resolvedOptions: () => ({ timeZone: "Asia/Calcutta" }),
        }) as unknown as Intl.DateTimeFormat) as unknown as typeof Intl.DateTimeFormat,
    );
    expect(browserTimeZone()).toBe("Asia/Kolkata");
  });

  it("shows saved Asia/Calcutta in Settings as Asia/Kolkata and saves the current name", async () => {
    const requests: Array<{ url: string; method: string; body: unknown }> = [];
    vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
      const url = requestUrl(input);
      const method = requestMethod(input, init);
      const body = typeof init?.body === "string" ? (JSON.parse(init.body) as unknown) : undefined;
      requests.push({ url, method, body });
      if (url === "/api/v1/me" && method === "GET") {
        return Promise.resolve(jsonResponse({ ...testMe, time_zone: "Asia/Calcutta" }));
      }
      if (url === "/api/v1/me" && method === "PATCH") {
        return Promise.resolve(jsonResponse({ ...testMe, time_zone: "Asia/Kolkata" }));
      }
      return Promise.reject(new Error(`Unexpected request: ${method} ${url}`));
    });

    render(
      <QueryClientProvider client={makeQueryClient()}>
        <MemoryRouter>
          <TimeZoneForm />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    const select = screen.getByRole("combobox", { name: "Time zone" });
    await waitFor(() => expect(select).toHaveValue("Asia/Kolkata"));
    const india = within(select).getByRole("option", { name: "India, IST" });
    expect(india).toHaveValue("Asia/Kolkata");
    expect(screen.getByText(/Current saved time zone/).textContent).toContain("Asia/Kolkata");
    expect(screen.queryByText(/Asia\/Calcutta/)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Save time zone" }));
    await waitFor(() => {
      const patch = requests.find(
        (request) => request.url === "/api/v1/me" && request.method === "PATCH",
      );
      expect(patch).toBeDefined();
      expect((patch?.body as { time_zone?: string }).time_zone).toBe("Asia/Kolkata");
    });
  });

  it("normalizes an edited deadline saved as Asia/Calcutta to Asia/Kolkata", async () => {
    const requests: Array<{ url: string; method: string; body: unknown }> = [];
    const existing = makeDeadline({ id: "deadline-calcutta", time_zone: "Asia/Calcutta" });
    vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
      const url = requestUrl(input);
      const method = requestMethod(input, init);
      const body = typeof init?.body === "string" ? (JSON.parse(init.body) as unknown) : undefined;
      requests.push({ url, method, body });
      if (url === "/api/v1/deadlines/deadline-calcutta" && method === "PATCH") {
        return Promise.resolve(jsonResponse({ ...existing, time_zone: "Asia/Kolkata" }));
      }
      return Promise.reject(new Error(`Unexpected request: ${method} ${url}`));
    });

    render(
      <QueryClientProvider client={makeQueryClient()}>
        <MemoryRouter>
          <DeadlineSection
            opportunityId="opp-1"
            deadlines={[existing]}
            userTimeZone="Asia/Kolkata"
            isLoading={false}
            error={null}
            onRetry={vi.fn()}
          />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    fireEvent.click(screen.getByRole("button", { name: "Edit final deadline" }));
    const zoneSelect = screen.getByLabelText(/Source time zone/);
    expect(zoneSelect).toHaveValue("Asia/Kolkata");
    const india = within(zoneSelect).getByRole("option", { name: "India, IST" });
    expect(india).toHaveValue("Asia/Kolkata");
    expect(within(zoneSelect).queryByRole("option", { name: /Calcutta/ })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => {
      expect(
        requests.some(
          (request) =>
            request.url === "/api/v1/deadlines/deadline-calcutta" && request.method === "PATCH",
        ),
      ).toBe(true);
    });
    const patch = requests.find(
      (request) =>
        request.url === "/api/v1/deadlines/deadline-calcutta" && request.method === "PATCH",
    );
    expect((patch?.body as { time_zone?: string }).time_zone).toBe("Asia/Kolkata");
  });

  it("saves the add-opportunity deadline with Europe/Madrid when Central European is chosen", async () => {
    const requests: Array<{ url: string; method: string; body: unknown }> = [];
    vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
      const url = requestUrl(input);
      const method = requestMethod(input, init);
      const body = typeof init?.body === "string" ? (JSON.parse(init.body) as unknown) : undefined;
      requests.push({ url, method, body });
      if (url === "/api/v1/me") {
        return Promise.resolve(jsonResponse(testMe));
      }
      if (url === "/api/v1/opportunities" && method === "POST") {
        return Promise.resolve(
          jsonResponse(makeOpportunity({ id: "opp-created", title: "MSc Computer Science" }), 201),
        );
      }
      return Promise.reject(new Error(`Unexpected request: ${method} ${url}`));
    });

    render(
      <QueryClientProvider client={makeQueryClient()}>
        <MemoryRouter initialEntries={["/opportunities/new"]}>
          <Routes>
            <Route path="/opportunities/new" element={<AddOpportunityPage />} />
            <Route path="*" element={<p>Saved</p>} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    fireEvent.change(screen.getByLabelText("Opportunity title"), {
      target: { value: "MSc Computer Science" },
    });
    const zoneSelect = await screen.findByLabelText(/Source time zone/);
    const central = within(zoneSelect).getByRole("option", {
      name: "Central European, CET/CEST",
    });
    expect(central).toHaveValue("Europe/Madrid");
    fireEvent.change(zoneSelect, { target: { value: central.getAttribute("value") ?? "" } });
    fireEvent.change(screen.getByLabelText("Date"), { target: { value: "2032-02-10" } });
    fireEvent.click(screen.getByRole("button", { name: "Confirm & save" }));

    await waitFor(() => {
      expect(
        requests.some(
          (request) => request.url === "/api/v1/opportunities" && request.method === "POST",
        ),
      ).toBe(true);
    });
    const post = requests.find(
      (request) => request.url === "/api/v1/opportunities" && request.method === "POST",
    );
    const body = post?.body as { deadlines?: Array<{ time_zone?: string }> };
    expect(body.deadlines?.[0]?.time_zone).toBe("Europe/Madrid");
  });

  it("saves the edited deadline with Europe/Madrid when Central European is chosen", async () => {
    const requests: Array<{ url: string; method: string; body: unknown }> = [];
    const existing = makeDeadline({ id: "deadline-edit", time_zone: "Europe/London" });
    vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
      const url = requestUrl(input);
      const method = requestMethod(input, init);
      const body = typeof init?.body === "string" ? (JSON.parse(init.body) as unknown) : undefined;
      requests.push({ url, method, body });
      if (url === "/api/v1/deadlines/deadline-edit" && method === "PATCH") {
        return Promise.resolve(jsonResponse({ ...existing, time_zone: "Europe/Madrid" }));
      }
      return Promise.reject(new Error(`Unexpected request: ${method} ${url}`));
    });

    render(
      <QueryClientProvider client={makeQueryClient()}>
        <MemoryRouter>
          <DeadlineSection
            opportunityId="opp-1"
            deadlines={[existing]}
            userTimeZone="Europe/London"
            isLoading={false}
            error={null}
            onRetry={vi.fn()}
          />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    fireEvent.click(screen.getByRole("button", { name: "Edit final deadline" }));
    const zoneSelect = screen.getByLabelText(/Source time zone/);
    expect(zoneSelect).toHaveValue("Europe/London");
    const central = within(zoneSelect).getByRole("option", {
      name: "Central European, CET/CEST",
    });
    expect(central).toHaveValue("Europe/Madrid");
    fireEvent.change(zoneSelect, { target: { value: central.getAttribute("value") ?? "" } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => {
      expect(
        requests.some(
          (request) =>
            request.url === "/api/v1/deadlines/deadline-edit" && request.method === "PATCH",
        ),
      ).toBe(true);
    });
    const patch = requests.find(
      (request) => request.url === "/api/v1/deadlines/deadline-edit" && request.method === "PATCH",
    );
    expect((patch?.body as { time_zone?: string }).time_zone).toBe("Europe/Madrid");
  });

  it("uses Opens in your time zone without cutoff wording for opens cards and previews", () => {
    const opens = makeDeadline({
      id: "deadline-opens",
      kind: "opens",
      local_time: null,
      utc_instant: "2032-02-10T00:00:00Z",
    });
    const card = render(<DeadlineSummary deadline={opens} userTimeZone="Europe/London" />);
    expect(card.container).toHaveTextContent("Opens in your time zone");
    expect(card.container.textContent ?? "").not.toMatch(/cutoff/i);
    card.unmount();

    const preview = render(
      <DeadlineFields
        value={{
          ...emptyDeadlineDraft("opens"),
          date: "2032-02-10",
          timeZone: "Europe/London",
        }}
        onChange={() => {}}
        userTimeZone="Europe/London"
        idPrefix="opens-preview"
      />,
    );
    expect(preview.container).toHaveTextContent("Opens in your time zone");
    expect(preview.container.textContent ?? "").not.toMatch(/cutoff/i);
    preview.unmount();

    const unavailable = render(
      <DeadlineSummary
        deadline={makeDeadline({
          id: "deadline-opens-missing",
          kind: "opens",
          local_year: null,
          local_month: 3,
          local_day: 1,
          local_time: null,
          time_zone: null,
          utc_instant: null,
        })}
        userTimeZone="Europe/London"
      />,
    );
    expect(unavailable.container.textContent ?? "").not.toMatch(/cutoff/i);
    unavailable.unmount();
  });

  it("renders dashboard urgency groups in the required order", async () => {
    const now = new Date("2032-01-10T12:00:00Z");
    const item: DashboardItem = {
      ...makeOpportunity({ id: "opp-all-groups", title: "All groups" }),
      deadlines: [
        makeDeadline({ id: "d-overdue", kind: "final", utc_instant: "2032-01-09T12:00:00Z" }),
        makeDeadline({ id: "d-week", kind: "final", utc_instant: "2032-01-15T12:00:00Z" }),
        makeDeadline({ id: "d-now-open", kind: "opens", utc_instant: "2032-01-09T12:00:00Z" }),
        makeDeadline({ id: "d-month", kind: "final", utc_instant: "2032-02-01T12:00:00Z" }),
        makeDeadline({ id: "d-later", kind: "final", utc_instant: "2032-03-01T12:00:00Z" }),
      ],
    };
    vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = requestUrl(input);
      if (url === "/api/v1/me") {
        return Promise.resolve(jsonResponse(testMe));
      }
      if (url === "/api/v1/dashboard") {
        return Promise.resolve(jsonResponse({ items: [item], truncated: false }));
      }
      return Promise.reject(new Error(`Unexpected request: GET ${url}`));
    });

    const view = render(
      <QueryClientProvider client={makeQueryClient()}>
        <MemoryRouter>
          <DashboardPage now={now} />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    expect(await screen.findByRole("heading", { level: 2, name: "Overdue" })).toBeInTheDocument();
    const headings = screen
      .getAllByRole("heading", { level: 2 })
      .map((heading) => heading.textContent);
    expect(headings).toEqual(["Overdue", "Next 7 days", "Now open", "Next 30 days", "Later"]);
    expect(screen.getByText("Opens in your time zone")).toBeInTheDocument();
    expect(view.container.textContent ?? "").not.toMatch(/cutoff/i);
  });
});
