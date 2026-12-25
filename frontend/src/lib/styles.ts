export const cardClass =
  "rounded-lg border border-stone-200 bg-white p-5 shadow-sm dark:border-stone-800 dark:bg-stone-900";

export const panelTitleClass = "text-base font-semibold text-stone-900 dark:text-stone-100";

export const labelClass = "block text-sm font-medium text-stone-700 dark:text-stone-300";

export const inputClass =
  "mt-1 w-full rounded-md border border-stone-300 bg-white px-3 py-2 text-sm text-stone-900 placeholder:text-stone-400 focus:border-teal-600 dark:border-stone-700 dark:bg-stone-950 dark:text-stone-100 dark:placeholder:text-stone-500";

export const helperClass = "text-xs leading-relaxed text-stone-600 dark:text-stone-400";

export function buttonClass(
  variant: "primary" | "secondary" | "quiet" | "danger" = "secondary",
): string {
  const base =
    "inline-flex items-center justify-center rounded-md border px-3 py-1.5 text-sm font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-60";
  switch (variant) {
    case "primary":
      return `${base} border-teal-700 bg-teal-700 text-white hover:bg-teal-800 dark:border-teal-500 dark:bg-teal-600 dark:hover:bg-teal-500`;
    case "quiet":
      return `${base} border-transparent bg-transparent text-teal-800 hover:bg-teal-50 dark:text-teal-300 dark:hover:bg-teal-950`;
    case "danger":
      return `${base} border-red-700 bg-red-700 text-white hover:bg-red-800 dark:border-red-600 dark:bg-red-700 dark:hover:bg-red-600`;
    default:
      return `${base} border-stone-300 bg-stone-50 text-stone-800 hover:bg-stone-100 dark:border-stone-700 dark:bg-stone-800 dark:text-stone-100 dark:hover:bg-stone-700`;
  }
}

export function linkButtonClass(variant: "primary" | "secondary" | "quiet" = "secondary"): string {
  return buttonClass(variant);
}

export const badgeBase =
  "inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[11px] font-semibold uppercase tracking-wide";

export const confirmedBadgeClass = `${badgeBase} border-teal-300 bg-teal-50 text-teal-900 dark:border-teal-800 dark:bg-teal-950 dark:text-teal-200`;

export const suggestedBadgeClass = `${badgeBase} border-amber-300 bg-amber-50 text-amber-950 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-200`;

export const dateOnlyBadgeClass = `${badgeBase} border-stone-300 bg-stone-100 text-stone-800 dark:border-stone-700 dark:bg-stone-800 dark:text-stone-200`;

export const manualBadgeClass = `${badgeBase} border-stone-300 bg-stone-50 text-stone-700 dark:border-stone-700 dark:bg-stone-900 dark:text-stone-300`;
