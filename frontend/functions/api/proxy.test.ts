import { describe, expect, it, vi } from "vitest";
import { onRequest, signProxyClientIp, stripCookieDomain } from "./[[path]]";

const SIGNED_CLIENT_IP = "203.0.113.5";
const PROXY_SECRET = "test-proxy-secret";
const SIGNATURE = "13b4da1eac50b303f9b433410c6980e629e28f5f5e182ab8c5de2e6f13e8182b";

describe("Pages API proxy", () => {
  it("signs CF-Connecting-IP with the shared proxy secret", async () => {
    await expect(signProxyClientIp(SIGNED_CLIENT_IP, PROXY_SECRET)).resolves.toBe(SIGNATURE);
  });

  it("strips Domain attribute from Set-Cookie headers", () => {
    const cookie =
      "session=abc123; Domain=api.onrender.com; Path=/; HttpOnly; Secure; SameSite=Lax";
    expect(stripCookieDomain(cookie)).toBe(
      "session=abc123; Path=/; HttpOnly; Secure; SameSite=Lax",
    );
  });

  it("fails cleanly with unified error shape when API_ORIGIN is unset", async () => {
    const response = await onRequest({
      request: new Request("https://duewatch.pages.dev/api/v1/health"),
      env: {},
    });
    expect(response.status).toBe(503);
    expect(await response.json()).toEqual({
      code: "proxy_not_configured",
      message: "API_ORIGIN is not configured.",
      details: null,
    });
  });

  it("forwards requests with manual redirect and rewrites Set-Cookie", async () => {
    const upstreamHeaders = new Headers({ "content-type": "application/json" });
    upstreamHeaders.append(
      "set-cookie",
      "session=one; Domain=backend.onrender.com; Path=/; HttpOnly",
    );
    upstreamHeaders.append("set-cookie", "csrf=two; Domain=backend.onrender.com; Path=/");

    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValue(
        new Response(JSON.stringify({ status: "ok" }), { headers: upstreamHeaders }),
      );

    const response = await onRequest({
      request: new Request("https://duewatch.pages.dev/api/v1/health?probe=1"),
      env: { API_ORIGIN: "https://backend.onrender.com" },
    });

    expect(fetchSpy).toHaveBeenCalledTimes(1);
    const [url, init] = fetchSpy.mock.calls[0] ?? [];
    expect(url).toBe("https://backend.onrender.com/api/v1/health?probe=1");
    expect(init?.redirect).toBe("manual");
    expect(response.status).toBe(200);

    const setCookies = (
      response.headers as Headers & { getSetCookie?: () => string[] }
    ).getSetCookie?.();
    if (setCookies) {
      expect(setCookies.every((c) => !c.includes("Domain="))).toBe(true);
    }

    fetchSpy.mockRestore();
  });

  it("forwards the browser Origin and CSRF header while targeting the backend host", async () => {
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValue(new Response(JSON.stringify({ status: "ok" }), { status: 200 }));

    const response = await onRequest({
      request: new Request("https://duewatch-djm.pages.dev/api/v1/auth/logout", {
        method: "POST",
        headers: {
          Origin: "https://duewatch-djm.pages.dev",
          "X-CSRF-Token": "csrf-token-value",
          Cookie: "duewatch_csrf=csrf-token-value",
        },
      }),
      env: { API_ORIGIN: "https://duewatch-api.onrender.com" },
    });

    expect(fetchSpy).toHaveBeenCalledTimes(1);
    const [url, init] = fetchSpy.mock.calls[0] ?? [];
    expect(url).toBe("https://duewatch-api.onrender.com/api/v1/auth/logout");
    const forwardedHeaders = new Headers(init?.headers);
    expect(forwardedHeaders.get("origin")).toBe("https://duewatch-djm.pages.dev");
    expect(forwardedHeaders.get("host")).toBe("duewatch-api.onrender.com");
    expect(forwardedHeaders.get("x-forwarded-host")).toBe("duewatch-djm.pages.dev");
    expect(forwardedHeaders.get("x-csrf-token")).toBe("csrf-token-value");
    expect(response.status).toBe(200);

    fetchSpy.mockRestore();
  });

  it("strips client-supplied identity headers and forwards a signed Cloudflare client IP", async () => {
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValue(new Response(JSON.stringify({ status: "ok" }), { status: 200 }));

    await onRequest({
      request: new Request("https://duewatch-djm.pages.dev/api/v1/auth/google/start", {
        method: "POST",
        headers: {
          "CF-Connecting-IP": SIGNED_CLIENT_IP,
          "X-Client-IP": "198.51.100.99",
          "X-Client-IP-Signature": "spoofed-signature",
        },
      }),
      env: {
        API_ORIGIN: "https://duewatch-api.onrender.com",
        PROXY_SHARED_SECRET: PROXY_SECRET,
      },
    });

    expect(fetchSpy).toHaveBeenCalledTimes(1);
    const [, init] = fetchSpy.mock.calls[0] ?? [];
    const forwardedHeaders = new Headers(init?.headers);
    expect(forwardedHeaders.get("x-client-ip")).toBe(SIGNED_CLIENT_IP);
    expect(forwardedHeaders.get("x-client-ip-signature")).toBe(SIGNATURE);
    expect(forwardedHeaders.get("cf-connecting-ip")).toBeNull();
    fetchSpy.mockRestore();
  });

  it("does not forward client identity headers when the shared secret is unset", async () => {
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValue(new Response(JSON.stringify({ status: "ok" }), { status: 200 }));

    await onRequest({
      request: new Request("https://duewatch-djm.pages.dev/api/v1/auth/google/start", {
        method: "POST",
        headers: {
          "CF-Connecting-IP": SIGNED_CLIENT_IP,
          "X-Client-IP": "198.51.100.99",
          "X-Client-IP-Signature": SIGNATURE,
        },
      }),
      env: { API_ORIGIN: "https://duewatch-api.onrender.com" },
    });

    expect(fetchSpy).toHaveBeenCalledTimes(1);
    const [, init] = fetchSpy.mock.calls[0] ?? [];
    const forwardedHeaders = new Headers(init?.headers);
    expect(forwardedHeaders.get("x-client-ip")).toBeNull();
    expect(forwardedHeaders.get("x-client-ip-signature")).toBeNull();
    expect(forwardedHeaders.get("cf-connecting-ip")).toBeNull();
    fetchSpy.mockRestore();
  });
});
