import type { ButtonHTMLAttributes, ReactNode } from "react";
import { errorMessage, isWakeupError } from "../lib/api";
import { buttonClass, cardClass } from "../lib/styles";

export function Button({
  variant = "secondary",
  className = "",
  type = "button",
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "primary" | "secondary" | "quiet" | "danger";
}) {
  return <button type={type} className={`${buttonClass(variant)} ${className}`} {...props} />;
}

export function ErrorAlert({
  error,
  fallback = "Something went wrong. Please try again.",
  onRetry,
  retryLabel = "Retry",
}: {
  error: unknown;
  fallback?: string;
  onRetry?: () => void;
  retryLabel?: string;
}) {
  const message = errorMessage(error, fallback);
  const wakeup = isWakeupError(error);
  return (
    <div
      role="alert"
      className="rounded-md border border-red-300 bg-red-50 p-3 text-sm text-red-900 dark:border-red-900 dark:bg-red-950 dark:text-red-200"
    >
      <p>{message}</p>
      {wakeup ? (
        <p className="mt-1 text-xs">
          The free-tier server may be waking up. Wait a moment and try again.
        </p>
      ) : null}
      {onRetry ? (
        <button type="button" onClick={onRetry} className={`mt-2 ${buttonClass("secondary")}`}>
          {retryLabel}
        </button>
      ) : null}
    </div>
  );
}

export function ServerWakeupBanner({ show }: { show: boolean }) {
  if (!show) {
    return null;
  }
  return (
    <div
      role="status"
      aria-live="polite"
      className="rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-950 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-100"
    >
      Server waking up — the free-tier backend can take up to a minute to start. This request will
      work once it is ready.
    </div>
  );
}

export function Notice({
  children,
  tone = "info",
}: {
  children: ReactNode;
  tone?: "info" | "warn";
}) {
  const classes =
    tone === "warn"
      ? "border-amber-300 bg-amber-50 text-amber-950 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-100"
      : "border-teal-200 bg-teal-50 text-teal-950 dark:border-teal-800 dark:bg-teal-950 dark:text-teal-100";
  return (
    <div role="status" className={`rounded-md border p-3 text-sm ${classes}`}>
      {children}
    </div>
  );
}

export function SkeletonBlock({ lines = 3 }: { lines?: number }) {
  return (
    <div role="status" aria-label="Loading" className={`${cardClass} animate-pulse space-y-3`}>
      <span className="sr-only">Loading…</span>
      {Array.from({ length: lines }).map((_, index) => (
        <div
          key={index}
          className="h-4 rounded bg-stone-200 dark:bg-stone-800"
          style={{ width: `${Math.max(45, 95 - index * 15)}%` }}
        />
      ))}
    </div>
  );
}

export function ErrorCard({
  error,
  fallback,
  onRetry,
  title = "Could not load this page",
}: {
  error: unknown;
  fallback?: string;
  onRetry?: () => void;
  title?: string;
}) {
  return (
    <section className={cardClass} aria-label={title}>
      <h2 className="text-base font-semibold text-stone-900 dark:text-stone-100">{title}</h2>
      <div className="mt-3">
        <ErrorAlert error={error} fallback={fallback} onRetry={onRetry} />
      </div>
    </section>
  );
}
