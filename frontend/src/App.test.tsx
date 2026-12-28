import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { BrowserRouter } from "react-router-dom";
import { App } from "./App";

function renderApp() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <App />
      </BrowserRouter>
    </QueryClientProvider>,
  );
}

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

import { afterEach, describe, expect, it, vi } from "vitest";

function mockApi(handlers: {
  health: () => Response | Promise<Response>;
  me: (callIndex: number) => Response | Promise<Response>;
  logout?: () => Response | Promise<Response>;
}) {
  let meCallCount = 0;
  let hasLoggedOut = false;
  return vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
    const url = requestUrl(input);
    if (url === "/api/v1/health") {
      return Promise.resolve(handlers.health());
    }
    if (url === "/api/v1/me") {
      meCallCount += 1;
      if (hasLoggedOut) {
        return Promise.resolve(unauthorized());
      }
      return Promise.resolve(handlers.me(meCallCount));
    }
    if (url === "/api/v1/auth/logout" && handlers.logout) {
      hasLoggedOut = true;
      return Promise.resolve(handlers.logout());
    }
    return Promise.reject(new Error(`Unexpected request: ${url}`));
  });
}

const unauthorized = () =>
  jsonResponse({ code: "unauthorized", message: "Sign in required.", details: null }, 401);

describe("DueWatch shell and auth", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    document.cookie = "duewatch_csrf=; max-age=0; path=/";
    window.history.pushState({}, "", "/");
  });

  it("renders app heading, healthy API status, and signed-out sign-in link", async () => {
    mockApi({
      health: () => jsonResponse({ status: "ok", app_name: "DueWatch", version: "0.1.0" }),
      me: unauthorized,
    });

    renderApp();

    expect(screen.getByRole("heading", { name: "DueWatch" })).toBeInTheDocument();
    expect(await screen.findByText("API reachable")).toBeInTheDocument();
    expect(screen.getByText(/Running DueWatch v0\.1\.0/)).toBeInTheDocument();
    expect(await screen.findByText(/Signed out/)).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    const signInLink = screen.getByRole("link", { name: /Sign in with Google/ });
    expect(signInLink).toHaveAttribute("href", "/api/v1/auth/google/start");
  });

  it("shows a friendly retry message for an OAuth error code on the home page", async () => {
    window.history.pushState({}, "", "/?auth_error=invalid_oauth_state");
    mockApi({
      health: () => jsonResponse({ status: "ok", app_name: "DueWatch", version: "0.1.0" }),
      me: unauthorized,
    });

    renderApp();

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Please try again");
    expect(alert).not.toHaveTextContent("invalid_oauth_state");
    const tryAgain = screen.getByRole("link", { name: "Try again" });
    expect(tryAgain).toHaveAttribute("href", "/api/v1/auth/google/start");
    expect(await screen.findByText(/Signed out/)).toBeInTheDocument();
  });

  it("uses a fixed friendly message for an unknown OAuth error code", async () => {
    window.history.pushState({}, "", "/?auth_error=unexpected_internal_code");
    mockApi({
      health: () => jsonResponse({ status: "ok", app_name: "DueWatch", version: "0.1.0" }),
      me: unauthorized,
    });

    renderApp();

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Sign-in could not be completed. Please try again.");
    expect(alert).not.toHaveTextContent("unexpected_internal_code");
    expect(screen.getByRole("link", { name: "Try again" })).toHaveAttribute(
      "href",
      "/api/v1/auth/google/start",
    );
  });

  it("shows server waking up state on 503 responses", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(() =>
      Promise.resolve(
        new Response("starting", {
          status: 503,
          headers: { "content-type": "text/plain" },
        }),
      ),
    );

    renderApp();

    expect(await screen.findByText("Server waking up")).toBeInTheDocument();
  });

  it("shows the signed-in profile and signs out with the CSRF token", async () => {
    document.cookie = "duewatch_csrf=csrf-token-value; path=/";
    mockApi({
      health: () => jsonResponse({ status: "ok", app_name: "DueWatch", version: "0.1.0" }),
      me: () =>
        jsonResponse({
          id: "8f0e0c2a-5b5f-4f4e-9a7a-9f4e7c0a1b2c",
          email: "ada@example.test",
          display_name: "Ada Student",
          avatar_url: null,
          time_zone: null,
          email_reminders_enabled: true,
        }),
      logout: () => jsonResponse({ status: "ok" }),
    });

    renderApp();

    expect(await screen.findByText(/Ada Student/)).toBeInTheDocument();
    expect(await screen.findByText(/ada@example.test/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Sign out/ }));

    await waitFor(() =>
      expect(screen.getByRole("link", { name: /Sign in with Google/ })).toHaveAttribute(
        "href",
        "/api/v1/auth/google/start",
      ),
    );
    expect(await screen.findByText(/Signed out/)).toBeInTheDocument();
  });

  it("shows a session error with a retry action when /me fails", async () => {
    let meCalls = 0;
    mockApi({
      health: () => jsonResponse({ status: "ok", app_name: "DueWatch", version: "0.1.0" }),
      me: () => {
        meCalls += 1;
        if (meCalls <= 2) {
          return jsonResponse(
            {
              code: "auth_unavailable",
              message: "Sign-in is temporarily unavailable.",
              details: null,
            },
            500,
          );
        }
        return unauthorized();
      },
    });

    renderApp();

    const alert = await screen.findByRole("alert", undefined, { timeout: 4000 });
    expect(alert).toHaveTextContent("Sign-in is temporarily unavailable.");
    fireEvent.click(screen.getByRole("button", { name: /Retry session check/ }));
    await waitFor(() => expect(screen.getByText(/Signed out/)).toBeInTheDocument());
  });

  it("removes browser default and the set-time-zone banner after saving a time zone", async () => {
    document.cookie = "duewatch_csrf=csrf-token-value; path=/";
    let savedTimeZone: string | null = null;
    const requests: Array<{ url: string; method: string; body: unknown }> = [];
    const profile = () => ({
      id: "8f0e0c2a-5b5f-4f4e-9a7a-9f4e7c0a1b2c",
      email: "ada@example.test",
      display_name: "Ada Student",
      avatar_url: null,
      time_zone: savedTimeZone,
      email_reminders_enabled: true,
    });
    vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
      const url = requestUrl(input);
      const method = init?.method ?? (input instanceof Request ? input.method : "GET");
      const body = typeof init?.body === "string" ? (JSON.parse(init.body) as unknown) : undefined;
      requests.push({ url, method, body });
      if (url === "/api/v1/health") {
        return Promise.resolve(
          jsonResponse({ status: "ok", app_name: "DueWatch", version: "0.1.0" }),
        );
      }
      if (url === "/api/v1/me" && method === "GET") {
        return Promise.resolve(jsonResponse(profile()));
      }
      if (url === "/api/v1/me" && method === "PATCH") {
        const patchBody = body as { time_zone?: string };
        savedTimeZone = patchBody.time_zone ?? null;
        return Promise.resolve(jsonResponse(profile()));
      }
      if (url === "/api/v1/dashboard") {
        return Promise.resolve(jsonResponse({ items: [], truncated: false }));
      }
      return Promise.reject(new Error(`Unexpected request: ${method} ${url}`));
    });

    window.history.pushState({}, "", "/settings");
    renderApp();

    expect(await screen.findByText(/No time zone saved yet/)).toBeInTheDocument();
    const select = screen.getByRole("combobox", { name: "Time zone" });
    const central = within(select).getByRole("option", {
      name: "Central European, CET/CEST",
    });
    expect(central).toHaveValue("Europe/Madrid");
    fireEvent.change(select, { target: { value: central.getAttribute("value") ?? "" } });
    fireEvent.click(screen.getByRole("button", { name: "Save time zone" }));

    expect(await screen.findByText("Time zone saved.")).toBeInTheDocument();
    await waitFor(() => {
      const patch = requests.find(
        (request) => request.url === "/api/v1/me" && request.method === "PATCH",
      );
      expect(patch).toBeDefined();
      expect((patch?.body as { time_zone?: string }).time_zone).toBe("Europe/Madrid");
    });

    fireEvent.click(screen.getByRole("link", { name: "Dashboard" }));
    expect(await screen.findByRole("heading", { name: "Dashboard" })).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.queryByText(/Set your time zone/i)).not.toBeInTheDocument();
      expect(screen.queryByText(/browser default/i)).not.toBeInTheDocument();
    });
  });
});
