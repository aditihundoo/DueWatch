import { afterEach, describe, expect, it, vi } from "vitest";
import { runTickWithRetry } from "./index";

const env = { API_ORIGIN: "https://backend.example.com", SCHEDULER_SECRET: "s" };

describe("runTickWithRetry", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("retries after a 502 and then succeeds", async () => {
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(new Response("", { status: 502 }))
      .mockResolvedValueOnce(new Response("{}", { status: 200 }));
    vi.spyOn(console, "error").mockImplementation(() => {});
    vi.spyOn(console, "info").mockImplementation(() => {});

    expect(await runTickWithRetry(env, [0, 0])).toBe(200);
    expect(fetchSpy).toHaveBeenCalledTimes(2);
  });

  it("does not retry a 401", async () => {
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValue(new Response("", { status: 401 }));
    vi.spyOn(console, "error").mockImplementation(() => {});

    expect(await runTickWithRetry(env, [0, 0])).toBe(401);
    expect(fetchSpy).toHaveBeenCalledTimes(1);
  });
});