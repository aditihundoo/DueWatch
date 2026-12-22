import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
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

describe("DueWatch Phase 0 shell", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders app heading and healthy API status", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ status: "ok", app_name: "DueWatch", version: "0.1.0" }), {
        status: 200,
        headers: { "content-type": "application/json" },
      }),
    );

    renderApp();

    expect(screen.getByRole("heading", { name: "DueWatch" })).toBeInTheDocument();
    expect(await screen.findByText("API reachable")).toBeInTheDocument();
    expect(screen.getByText(/Running DueWatch v0\.1\.0/)).toBeInTheDocument();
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
});
