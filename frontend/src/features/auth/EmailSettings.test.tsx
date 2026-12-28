import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { BrowserRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "../../App";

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

function renderSettings() {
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

interface RecordedRequest {
  url: string;
  method: string;
  csrfToken: string | null;
  body: unknown;
}

function recordFetch(
  handler: (request: RecordedRequest) => Response | Promise<Response>,
): RecordedRequest[] {
  const requests: RecordedRequest[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
    const headers = new Headers(init?.headers);
    const request: RecordedRequest = {
      url: requestUrl(input),
      method: requestMethod(input, init),
      csrfToken: headers.get("X-CSRF-Token"),
      body: typeof init?.body === "string" ? (JSON.parse(init.body) as unknown) : undefined,
    };
    requests.push(request);
    return Promise.resolve(handler(request));
  });
  return requests;
}

afterEach(() => {
  vi.restoreAllMocks();
  document.cookie = "duewatch_csrf=; max-age=0; path=/";
  window.history.pushState({}, "", "/");
});

describe("email reminder settings", () => {
  it("toggles the account switch and sends a test email while reminders are off", async () => {
    document.cookie = "duewatch_csrf=csrf-token-value; path=/";
    let emailEnabled = true;
    const profile = () => ({
      id: "8f0e0c2a-5b5f-4f4e-9a7a-9f4e7c0a1b2c",
      email: "ada@example.test",
      display_name: "Ada Student",
      avatar_url: null,
      time_zone: "Europe/London",
      email_reminders_enabled: emailEnabled,
    });
    const requests = recordFetch((request) => {
      if (request.url === "/api/v1/health") {
        return jsonResponse({ status: "ok", app_name: "DueWatch", version: "0.1.0" });
      }
      if (request.url === "/api/v1/me" && request.method === "GET") {
        return jsonResponse(profile());
      }
      if (request.url === "/api/v1/me" && request.method === "PATCH") {
        const body = request.body as { email_reminders_enabled?: boolean };
        emailEnabled = Boolean(body.email_reminders_enabled);
        return jsonResponse(profile());
      }
      if (request.url === "/api/v1/me/test-email" && request.method === "POST") {
        return jsonResponse({ status: "sent" });
      }
      return jsonResponse({ code: "unexpected", message: request.url, details: null }, 500);
    });

    window.history.pushState({}, "", "/settings");
    renderSettings();

    const checkbox = await screen.findByRole("checkbox", { name: /Email reminders/ });
    expect(checkbox).toBeChecked();

    fireEvent.click(checkbox);

    await waitFor(() => expect(checkbox).not.toBeChecked());
    expect(await screen.findByText("Email reminders turned off.")).toBeInTheDocument();
    const patch = requests.find(
      (request) => request.url === "/api/v1/me" && request.method === "PATCH",
    );
    expect(patch?.body).toEqual({ email_reminders_enabled: false });
    expect(patch?.csrfToken).toBe("csrf-token-value");

    fireEvent.click(screen.getByRole("button", { name: "Send test email" }));

    expect(
      await screen.findByText("Test email sent to your sign-in email address."),
    ).toBeInTheDocument();
    const testRequest = requests.find(
      (request) => request.url === "/api/v1/me/test-email" && request.method === "POST",
    );
    expect(testRequest).toBeDefined();
    expect(testRequest?.body).toBeUndefined();
    expect(testRequest?.csrfToken).toBe("csrf-token-value");
    expect(checkbox).not.toBeChecked();
  });

  it("shows a rate limit error from the test email action and allows retrying", async () => {
    document.cookie = "duewatch_csrf=csrf-token-value; path=/";
    recordFetch((request) => {
      if (request.url === "/api/v1/health") {
        return jsonResponse({ status: "ok", app_name: "DueWatch", version: "0.1.0" });
      }
      if (request.url === "/api/v1/me" && request.method === "GET") {
        return jsonResponse({
          id: "8f0e0c2a-5b5f-4f4e-9a7a-9f4e7c0a1b2c",
          email: "ada@example.test",
          display_name: "Ada Student",
          avatar_url: null,
          time_zone: "Europe/London",
          email_reminders_enabled: false,
        });
      }
      if (request.url === "/api/v1/me/test-email" && request.method === "POST") {
        return jsonResponse(
          {
            code: "test_email_rate_limited",
            message: "Too many test emails. Please wait and try again.",
            details: null,
          },
          429,
        );
      }
      return jsonResponse({ code: "unexpected", message: request.url, details: null }, 500);
    });

    window.history.pushState({}, "", "/settings");
    renderSettings();

    const button = await screen.findByRole("button", { name: "Send test email" });
    expect(screen.getByRole("checkbox", { name: /Email reminders/ })).not.toBeChecked();
    fireEvent.click(button);

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Too many test emails. Please wait and try again.");
    await waitFor(() => expect(button).not.toBeDisabled());
  });
});
