export interface ProxyEnv {
  API_ORIGIN?: string;
  PROXY_SHARED_SECRET?: string;
}

export interface PagesFunctionContext {
  request: Request;
  env: ProxyEnv;
}

const UPSTREAM_TIMEOUT_MS = 70_000;
const CLIENT_IP_HEADER = "x-client-ip";
const CLIENT_IP_SIGNATURE_HEADER = "x-client-ip-signature";
const CF_CONNECTING_IP_HEADER = "cf-connecting-ip";
const CLIENT_IP_SIGNATURE_CONTEXT = "duewatch-proxy-client-ip-v1:";

function jsonError(status: number, code: string, message: string): Response {
  return new Response(JSON.stringify({ code, message, details: null }), {
    status,
    headers: { "content-type": "application/json; charset=utf-8" },
  });
}

export function stripCookieDomain(cookieHeader: string): string {
  return cookieHeader.replace(/;\s*Domain=[^;]+/gi, "");
}

export async function signProxyClientIp(clientIp: string, secret: string): Promise<string> {
  const encoder = new TextEncoder();
  const key = await crypto.subtle.importKey(
    "raw",
    encoder.encode(secret),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"],
  );
  const signature = await crypto.subtle.sign(
    "HMAC",
    key,
    encoder.encode(`${CLIENT_IP_SIGNATURE_CONTEXT}${clientIp}`),
  );
  return Array.from(new Uint8Array(signature), (byte) => byte.toString(16).padStart(2, "0")).join(
    "",
  );
}

function getSetCookieValues(headers: Headers): string[] {
  const maybeGetSetCookie = (headers as Headers & { getSetCookie?: () => string[] }).getSetCookie;
  if (typeof maybeGetSetCookie === "function") {
    return maybeGetSetCookie.call(headers);
  }
  const single = headers.get("set-cookie");
  return single ? [single] : [];
}

export async function onRequest(context: PagesFunctionContext): Promise<Response> {
  const { request, env } = context;
  const rawOrigin = env.API_ORIGIN?.trim();

  if (!rawOrigin) {
    return jsonError(503, "proxy_not_configured", "API_ORIGIN is not configured.");
  }

  let upstreamBase: URL;
  try {
    upstreamBase = new URL(rawOrigin);
  } catch {
    return jsonError(503, "proxy_misconfigured", "API_ORIGIN is invalid.");
  }

  const incomingUrl = new URL(request.url);
  const targetUrl = new URL(`${incomingUrl.pathname}${incomingUrl.search}`, upstreamBase);

  const forwardHeaders = new Headers(request.headers);
  // Never trust client-supplied proxy identity headers; only this function may
  // set them after signing Cloudflare's CF-Connecting-IP with the shared secret.
  forwardHeaders.delete(CLIENT_IP_HEADER);
  forwardHeaders.delete(CLIENT_IP_SIGNATURE_HEADER);
  forwardHeaders.delete(CF_CONNECTING_IP_HEADER);
  forwardHeaders.set("host", upstreamBase.host);
  forwardHeaders.set("x-forwarded-host", incomingUrl.host);
  forwardHeaders.set("x-forwarded-proto", incomingUrl.protocol.replace(":", ""));

  const connectingIp = request.headers.get(CF_CONNECTING_IP_HEADER)?.trim();
  const proxySecret = env.PROXY_SHARED_SECRET?.trim();
  if (connectingIp && proxySecret) {
    forwardHeaders.set(CLIENT_IP_HEADER, connectingIp);
    forwardHeaders.set(
      CLIENT_IP_SIGNATURE_HEADER,
      await signProxyClientIp(connectingIp, proxySecret),
    );
  }

  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), UPSTREAM_TIMEOUT_MS);

  const hasBody = request.method !== "GET" && request.method !== "HEAD";

  try {
    const upstreamResponse = await fetch(targetUrl.toString(), {
      method: request.method,
      headers: forwardHeaders,
      body: hasBody ? request.body : undefined,
      redirect: "manual",
      signal: controller.signal,
    });

    const responseHeaders = new Headers(upstreamResponse.headers);
    const setCookies = getSetCookieValues(upstreamResponse.headers);
    if (setCookies.length > 0) {
      responseHeaders.delete("set-cookie");
      for (const cookie of setCookies) {
        responseHeaders.append("set-cookie", stripCookieDomain(cookie));
      }
    }

    return new Response(upstreamResponse.body, {
      status: upstreamResponse.status,
      statusText: upstreamResponse.statusText,
      headers: responseHeaders,
    });
  } catch (error) {
    if (error instanceof Error && error.name === "AbortError") {
      return jsonError(
        504,
        "upstream_timeout",
        "The backend took too long to respond. It may still be waking up.",
      );
    }
    return jsonError(
      502,
      "upstream_unavailable",
      "The backend is temporarily unavailable. Please retry shortly.",
    );
  } finally {
    clearTimeout(timeoutId);
  }
}
