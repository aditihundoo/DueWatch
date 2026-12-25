import {
  dateOnlyCutoffText,
  formatInstantInYourTime,
  formatZoneLabel,
  parseTimeValue,
} from "../../lib/datetime";
import { helperClass, inputClass, labelClass } from "../../lib/styles";
import { DEADLINE_KINDS, type Deadline, type DeadlineKind } from "../../lib/types";
import { evaluateDeadlineDraft, type DeadlineDraft } from "./deadlineDraft";
import { COMMON_TIME_ZONES } from "./timeZones";

export function DeadlineFields({
  value,
  onChange,
  userTimeZone,
  initial,
  idPrefix,
  errors = [],
  showConfirmedToggle = false,
  onRemove,
  removeLabel = "Remove deadline",
}: {
  value: DeadlineDraft;
  onChange: (next: DeadlineDraft) => void;
  userTimeZone: string;
  initial?: Deadline;
  idPrefix: string;
  errors?: string[];
  showConfirmedToggle?: boolean;
  onRemove?: () => void;
  removeLabel?: string;
}) {
  const evaluation = evaluateDeadlineDraft(value, initial);
  const updateSchedule = (
    patch: Partial<Pick<DeadlineDraft, "kind" | "date" | "time" | "timeZone">>,
  ) => {
    onChange({ ...value, ...patch, disambiguation: "" });
  };
  const timeZoneListId = `${idPrefix}-time-zones`;
  const ambiguous = evaluation.resolution?.status === "ambiguous" ? evaluation.resolution : null;
  const nonexistent = evaluation.resolution?.status === "nonexistent";
  const savedChoice =
    ambiguous && evaluation.unchanged && initial?.utc_instant
      ? ambiguous.earlier.getTime() === new Date(initial.utc_instant).getTime()
        ? "earlier"
        : ambiguous.later.getTime() === new Date(initial.utc_instant).getTime()
          ? "later"
          : null
      : null;

  let previewText: string | null = null;
  if (evaluation.utc) {
    if (value.time.trim() === "") {
      previewText = `Effective cutoff in your time zone: ${dateOnlyCutoffText(
        value.kind,
        evaluation.utc,
        userTimeZone,
      )}`;
    } else {
      previewText = `In your time zone: ${formatInstantInYourTime(
        evaluation.utc,
        userTimeZone,
        ", ",
      )}`;
    }
  }

  return (
    <div className="space-y-3">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <div>
          <label htmlFor={`${idPrefix}-kind`} className={labelClass}>
            Deadline kind
          </label>
          <select
            id={`${idPrefix}-kind`}
            value={value.kind}
            onChange={(event) => updateSchedule({ kind: event.target.value as DeadlineKind })}
            className={inputClass}
          >
            {DEADLINE_KINDS.map((kind) => (
              <option key={kind} value={kind}>
                {kind}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label htmlFor={`${idPrefix}-date`} className={labelClass}>
            Date
          </label>
          <input
            id={`${idPrefix}-date`}
            type="date"
            value={value.date}
            onChange={(event) => updateSchedule({ date: event.target.value })}
            className={inputClass}
          />
        </div>
        <div>
          <label htmlFor={`${idPrefix}-time`} className={labelClass}>
            Time (optional)
          </label>
          <input
            id={`${idPrefix}-time`}
            type="time"
            value={value.time}
            onChange={(event) => updateSchedule({ time: event.target.value })}
            className={inputClass}
          />
          <p className="mt-1 text-xs text-stone-600 dark:text-stone-400">Empty means date-only.</p>
        </div>
        <div>
          <label htmlFor={`${idPrefix}-time-zone`} className={labelClass}>
            Source time zone (required)
          </label>
          <input
            id={`${idPrefix}-time-zone`}
            type="text"
            list={timeZoneListId}
            value={value.timeZone}
            onChange={(event) => updateSchedule({ timeZone: event.target.value })}
            placeholder="e.g. Europe/London"
            autoComplete="off"
            className={inputClass}
          />
          <datalist id={timeZoneListId}>
            {COMMON_TIME_ZONES.map((zone) => (
              <option key={zone} value={zone} />
            ))}
          </datalist>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-2 text-xs text-stone-600 dark:text-stone-400">
        {value.time.trim() === "" ? (
          <span className="inline-flex items-center rounded-md border border-stone-300 bg-stone-100 px-2 py-0.5 text-[11px] font-semibold uppercase tracking-wide text-stone-800 dark:border-stone-700 dark:bg-stone-800 dark:text-stone-200">
            Date only — no time
          </span>
        ) : null}
        <span>Manual entry</span>
        {value.timeZone.trim() && evaluation.resolution?.status === "unique"
          ? `Source zone ${formatZoneLabel(value.timeZone.trim(), evaluation.utc ?? undefined)}`
          : null}
      </div>

      {value.timeZone.trim() &&
      evaluation.resolution?.status === "unique" &&
      value.date &&
      parseTimeValue(value.time || "00:00") ? (
        <p className={helperClass}>
          No time given means 00:00 in {value.timeZone.trim()} when the date is date-only.
        </p>
      ) : null}

      {previewText ? (
        <p className="rounded-md border border-teal-200 bg-teal-50 px-3 py-2 text-sm text-teal-950 dark:border-teal-800 dark:bg-teal-950 dark:text-teal-100">
          <span className="block text-xs font-semibold uppercase tracking-wide">
            {value.time.trim() === "" ? "Date-only cutoff" : "Your time"}
          </span>
          {previewText}
        </p>
      ) : null}

      {nonexistent ? (
        <p role="alert" className="text-sm text-red-800 dark:text-red-300">
          That local time does not exist in {value.timeZone.trim()} because of a daylight-saving
          change. Choose another time.
        </p>
      ) : null}

      {ambiguous ? (
        <fieldset className="rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-950 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-100">
          <legend className="px-1 text-xs font-semibold uppercase tracking-wide">
            Daylight saving overlap
          </legend>
          <p>
            This local time occurs twice in {value.timeZone.trim()} when clocks go back.
            {savedChoice && !value.disambiguation
              ? ` Your saved choice (${savedChoice} occurrence) is kept unless you choose another.`
              : " Choose the occurrence you mean."}
          </p>
          <div className="mt-2 flex flex-wrap gap-4">
            <label className="inline-flex items-center gap-2">
              <input
                type="radio"
                name={`${idPrefix}-disambiguation`}
                checked={value.disambiguation === "earlier"}
                onChange={() => onChange({ ...value, disambiguation: "earlier" })}
              />
              Earlier occurrence
            </label>
            <label className="inline-flex items-center gap-2">
              <input
                type="radio"
                name={`${idPrefix}-disambiguation`}
                checked={value.disambiguation === "later"}
                onChange={() => onChange({ ...value, disambiguation: "later" })}
              />
              Later occurrence
            </label>
          </div>
        </fieldset>
      ) : null}

      {showConfirmedToggle ? (
        <label className="inline-flex items-center gap-2 text-sm text-stone-700 dark:text-stone-300">
          <input
            type="checkbox"
            checked={value.confirmed}
            onChange={(event) => onChange({ ...value, confirmed: event.target.checked })}
          />
          Confirmed — I checked this date and time
        </label>
      ) : (
        <p className={helperClass}>Saving marks this manually entered deadline as Confirmed.</p>
      )}

      {errors.length > 0 ? (
        <ul role="alert" className="space-y-1 text-sm text-red-800 dark:text-red-300">
          {errors.map((message) => (
            <li key={message}>{message}</li>
          ))}
        </ul>
      ) : null}

      {onRemove ? (
        <button
          type="button"
          onClick={onRemove}
          aria-label={removeLabel}
          className="rounded-md border border-transparent px-2 py-1 text-sm font-medium text-stone-700 hover:bg-stone-100 dark:text-stone-300 dark:hover:bg-stone-800"
        >
          Remove deadline
        </button>
      ) : null}
    </div>
  );
}
