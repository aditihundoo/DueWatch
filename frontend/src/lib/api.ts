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

export async function apiGet<T>(path: string, signal?: AbortSignal): Promise<T> {
  const response = await fetch(path, {
    method: "GET",
    headers: { Accept: "application/json" },
    credentials: "same-origin",
    signal,
  });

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

  return (await response.json()) as T;
}
