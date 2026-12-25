export interface ApiErrorBody {
  code: string;
  message: string;
  details: unknown;
}

export class ApiError extends Error {
  public readonly status: number;
  public readonly code: string;
  public readonly details: unknown;

  constructor(status: number, body: ApiErrorBody) {
    super(body.message);
    this.name = "ApiError";
    this.status = status;
    this.code = body.code;
    this.details = body.details;
  }
}

export function isWakeupStatus(status: number): boolean {
  return status === 502 || status === 503 || status === 504;
}

export function isWakeupError(error: unknown): boolean {
  return error instanceof ApiError && isWakeupStatus(error.status);
}

export function errorMessage(error: unknown, fallback: string): string {
  if (error instanceof Error && error.message) {
    return error.message;
  }
  return fallback;
}

async function parseResponse<T>(response: Response): Promise<T> {
  if (!response.ok) {
    let body: ApiErrorBody = {
      code: `http_${response.status}`,
      message: `Request failed with status ${response.status}.`,
      details: null,
    };
    try {
      const parsed = (await response.json()) as Partial<ApiErrorBody>;
      if (typeof parsed.code === "string" && typeof parsed.message === "string") {
        body = {
          code: parsed.code,
          message: parsed.message,
          details: parsed.details ?? null,
        };
      }
    } catch {
      // Upstream returned a non-JSON error page (e.g. cold-start proxy error).
    }
    throw new ApiError(response.status, body);
  }

  if (response.status === 204) {
    return undefined as T;
  }

  return (await response.json()) as T;
}

function readCookie(name: string): string | null {
  if (typeof document === "undefined") {
    return null;
  }
  const prefix = `${encodeURIComponent(name)}=`;
  for (const part of document.cookie.split(";")) {
    const trimmed = part.trim();
    if (trimmed.startsWith(prefix)) {
      try {
        return decodeURIComponent(trimmed.slice(prefix.length));
      } catch {
        return null;
      }
    }
  }
  return null;
}

export async function apiGet<T>(path: string, signal?: AbortSignal): Promise<T> {
  const response = await fetch(path, {
    method: "GET",
    headers: { Accept: "application/json" },
    credentials: "same-origin",
    signal,
  });
  return parseResponse<T>(response);
}

async function apiSend<T>(method: "POST" | "PATCH" | "DELETE", path: string, body?: unknown) {
  const headers: Record<string, string> = { Accept: "application/json" };
  const csrfToken = readCookie("duewatch_csrf");
  if (csrfToken) {
    headers["X-CSRF-Token"] = csrfToken;
  }
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
  }
  const init: RequestInit = {
    method,
    headers,
    credentials: "same-origin",
  };
  if (body !== undefined) {
    init.body = JSON.stringify(body);
  }
  const response = await fetch(path, init);
  return parseResponse<T>(response);
}

export function apiPost<T>(path: string, body?: unknown): Promise<T> {
  return apiSend<T>("POST", path, body);
}

export function apiPatch<T>(path: string, body?: unknown): Promise<T> {
  return apiSend<T>("PATCH", path, body);
}

export function apiDelete<T = void>(path: string): Promise<T> {
  return apiSend<T>("DELETE", path);
}
