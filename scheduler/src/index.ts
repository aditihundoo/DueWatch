export interface SchedulerEnv {
  API_ORIGIN?: string;
  SCHEDULER_SECRET?: string;
}

export interface TickCounts {
  claimed: number;
  succeeded: number;
  failed: number;
  deferred: number;
  remaining: number;
}

export interface ScheduledEventLike {
  scheduledTime: number;
  cron: string;
}

export interface ExecutionContextLike {
  waitUntil(promise: Promise<unknown>): void;
}

const TICK_TIMEOUT_MS = 90_000;

function isTickCounts(value: unknown): value is TickCounts {
  if (!value || typeof value !== "object") return false;
  const record = value as Record<string, unknown>;
  return (
    typeof record.claimed === "number" &&
    typeof record.succeeded === "number" &&
    typeof record.failed === "number" &&
    typeof record.deferred === "number" &&
    typeof record.remaining === "number"
  );
}

/**
 * Call Render's authenticated `/api/v1/internal/tick` endpoint.
 * Logs HTTP status and integer counts only — never secrets, URLs, emails, or page text.
 */
export async function runScheduledTick(env: SchedulerEnv): Promise<number> {
  const origin = env.API_ORIGIN?.trim();
  const secret = env.SCHEDULER_SECRET?.trim();

  if (!origin || !secret) {
    console.error("scheduler_tick_error reason=missing_config");
    return 503;
  }

  let tickUrl: string;
  try {
    tickUrl = new URL("/api/v1/internal/tick", origin).toString();
  } catch {
    console.error("scheduler_tick_error reason=invalid_origin");
    return 503;
  }

  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), TICK_TIMEOUT_MS);

  try {
    const response = await fetch(tickUrl, {
      method: "POST",
      headers: {
        "X-Scheduler-Secret": secret,
        Accept: "application/json",
      },
      signal: controller.signal,
    });

    if (!response.ok) {
      console.error(`scheduler_tick_failed status=${response.status}`);
      return response.status;
    }

    const body = (await response.json()) as unknown;
    if (isTickCounts(body)) {
      console.info(
        `scheduler_tick_ok status=${response.status} claimed=${body.claimed} succeeded=${body.succeeded} failed=${body.failed} deferred=${body.deferred} remaining=${body.remaining}`,
      );
    } else {
      console.info(`scheduler_tick_ok status=${response.status} counts=unavailable`);
    }
    return response.status;
  } catch (error) {
    const reason = error instanceof Error && error.name === "AbortError" ? "timeout" : "network";
    console.error(`scheduler_tick_error reason=${reason}`);
    return reason === "timeout" ? 504 : 502;
  } finally {
    clearTimeout(timeoutId);
  }
}

const RETRYABLE_STATUSES = [502, 503, 504];

export async function runTickWithRetry(
  env: SchedulerEnv,
  delaysMs: number[] = [20_000, 40_000],
): Promise<number> {
  let status = await runScheduledTick(env);
  for (const delay of delaysMs) {
    if (!RETRYABLE_STATUSES.includes(status)) break;
    await new Promise((resolve) => setTimeout(resolve, delay));
    status = await runScheduledTick(env);
  }
  return status;
}

export default {
  async scheduled(
    _event: ScheduledEventLike,
    env: SchedulerEnv,
    ctx: ExecutionContextLike,
  ): Promise<void> {
    ctx.waitUntil(runTickWithRetry(env));
  },
};