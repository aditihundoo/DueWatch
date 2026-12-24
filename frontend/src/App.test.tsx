import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { BrowserRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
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

function mockApi(handlers: {
  health: () => Response | Promise<Response>;
  me: () => Response | Promise<Response>;
  logout?: () => Response | Promise<Response>;
}) {
  return vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
    const url = requestUrl(input);
    if (url === "/api/v1/health") {
      return Promise.resolve(handlers.health());
    }
    if (url === "/api/v1/me") {
      return Promise.resolve(handlers.me());
    }
    if (url === "/api/v1/auth/logout" && handlers.logout) {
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
    expect(await screen.findByText("Signed out")).toBeInTheDocument();
    const signInLink = screen.getByRole("link", { name: "Sign in with Google" });
    expect(signInLink).toHaveAttribute("href", "/api/v1/auth/google/start");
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
    const fetchMock = mockApi({
      health: () => jsonResponse({ status: "ok", app_name: "DueWatch", version: "0.1.0" }),
      me: () =>
        jsonResponse({
          id: "8f0e0c2a-5b5f-4f4e-9a7a-9f4e7c0a1b2c",
          email: "ada@example.test",
          display_name: "Ada Student",
          avatar_url: null,
          time_zone: null,
        }),
      logout: () => jsonResponse({ status: "ok" }),
    });

    renderApp();

    expect(await screen.findByText("Ada Student")).toBeInTheDocument();
    expect(screen.getByText("ada@example.test")).toBeInTheDocument();
    expect(screen.getByText("Signed in")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));

    expect(await screen.findByText("Signed out")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Sign in with Google" })).toBeInTheDocument();

    const logoutCall = fetchMock.mock.calls.find(
      ([input]) => requestUrl(input) === "/api/v1/auth/logout",
    );
    expect(logoutCall).toBeDefined();
    const init = logoutCall?.[1];
    expect(init?.method).toBe("POST");
    expect(init?.credentials).toBe("same-origin");
    expect(init?.headers).toMatchObject({ "X-CSRF-Token": "csrf-token-value" });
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
    fireEvent.click(screen.getByRole("button", { name: "Retry session check" }));
    await waitFor(() => expect(screen.getByText("Signed out")).toBeInTheDocument());
  });
});
