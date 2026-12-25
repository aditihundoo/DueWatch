import type { OpportunityStatus } from "../../lib/types";

export const STATUS_LABELS: Record<OpportunityStatus, string> = {
  interested: "Interested",
  preparing: "Preparing",
  submitted: "Submitted",
  result_awaited: "Result awaited",
  accepted: "Accepted",
  rejected: "Rejected",
  closed: "Closed",
};

export const STATUS_BADGE_CLASSES: Record<OpportunityStatus, string> = {
  interested:
    "border-stone-300 bg-stone-100 text-stone-800 dark:border-stone-700 dark:bg-stone-800 dark:text-stone-200",
  preparing:
    "border-teal-300 bg-teal-50 text-teal-900 dark:border-teal-800 dark:bg-teal-950 dark:text-teal-200",
  submitted:
    "border-sky-300 bg-sky-50 text-sky-900 dark:border-sky-800 dark:bg-sky-950 dark:text-sky-200",
  result_awaited:
    "border-amber-300 bg-amber-50 text-amber-950 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-200",
  accepted:
    "border-emerald-300 bg-emerald-50 text-emerald-900 dark:border-emerald-800 dark:bg-emerald-950 dark:text-emerald-200",
  rejected:
    "border-red-300 bg-red-50 text-red-900 dark:border-red-900 dark:bg-red-950 dark:text-red-200",
  closed:
    "border-stone-400 bg-stone-200 text-stone-900 dark:border-stone-600 dark:bg-stone-800 dark:text-stone-100",
};
