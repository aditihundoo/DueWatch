import { afterEach, describe, expect, it, vi } from "vitest";
import { runScheduledTick } from "./index";

describe("runScheduledTick", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("fails closed when config is missing without calling fetch", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch");
    const errSpy = vi.spyOn(console, "error").mockImplementation(() => {});

    const status = await runScheduledTick({});

    expect(status).toBe(503);
    expect(fetchSpy).not.toHaveBeenCalled();
    expect(errSpy).toHaveBeenCalledWith("scheduler_tick_error reason=missing_config");
  });

  it("posts with X-Scheduler-Secret and logs counts only (no URL or secret)", async () => {
    const secret = "super-secret-value";
    const origin = "https://private-backend.example.com";
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(
        JSON.stringify({ claimed: 2, succeeded: 2, failed: 0, deferred: 0, remaining: 1 }),
        { status: 200, headers: { "content-type": "application/json" } },
      ),
    );
    const infoSpy = vi.spyOn(console, "info").mockImplementation(() => {});

    const status = await runScheduledTick({ API_ORIGIN: origin, SCHEDULER_SECRET: secret });

    expect(status).toBe(200);
    expect(fetchSpy).toHaveBeenCalledTimes(1);
    const [url, init] = fetchSpy.mock.calls[0] ?? [];
    expect(url).toBe(`${origin}/api/v1/internal/tick`);
    expect(init?.method).toBe("POST");
    expect((init?.headers as Record<string, string>)["X-Scheduler-Secret"]).toBe(secret);

    const logged = infoSpy.mock.calls.flat().join(" ");
    expect(logged).toContain("claimed=2");
    expect(logged).toContain("remaining=1");
    expect(logged).not.toContain(secret);
    expect(logged).not.toContain(origin);
  });

  it("logs timeout errors without leaking URL or secret", async () => {
    const secret = "super-secret-value";
    const abortError = new Error("aborted");
    abortError.name = "AbortError";
    vi.spyOn(globalThis, "fetch").mockRejectedValue(abortError);
    const errSpy = vi.spyOn(console, "error").mockImplementation(() => {});

    const status = await runScheduledTick({
      API_ORIGIN: "https://backend.example.com",
      SCHEDULER_SECRET: secret,
    });

    expect(status).toBe(504);
    expect(errSpy).toHaveBeenCalledWith("scheduler_tick_error reason=timeout");
    expect(errSpy.mock.calls.flat().join(" ")).not.toContain(secret);
  });
});
