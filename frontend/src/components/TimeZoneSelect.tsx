import { useMemo } from "react";
import { buildTimeZoneOptions, formatTimeZoneCityLabel } from "../features/tracker/timeZones";
import { inputClass } from "../lib/styles";

export function TimeZoneSelect({
  id,
  value,
  onChange,
  className = inputClass,
  disabled = false,
  ariaDescribedBy,
}: {
  id: string;
  value: string;
  onChange: (value: string) => void;
  className?: string;
  disabled?: boolean;
  ariaDescribedBy?: string;
}) {
  const { common, cities } = useMemo(() => buildTimeZoneOptions(), []);
  const knownValues = useMemo(
    () =>
      new Set([...common.map((option) => option.value), ...cities.map((option) => option.value)]),
    [common, cities],
  );
  const savedMissing = value && !knownValues.has(value) ? value : null;

  return (
    <div>
      <select
        id={id}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        disabled={disabled}
        aria-describedby={ariaDescribedBy}
        className={className}
      >
        <option value="">Select a time zone</option>
        <optgroup label="Common">
          {common.map((option) => (
            <option key={`${option.label}-${option.value}`} value={option.value}>
              {option.label}
            </option>
          ))}
        </optgroup>
        {savedMissing ? (
          <optgroup label="Saved time zone">
            <option value={savedMissing}>{formatTimeZoneCityLabel(savedMissing)}</option>
          </optgroup>
        ) : null}
        <optgroup label="All cities">
          {cities.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </optgroup>
      </select>
      {!value ? (
        <p className="mt-1 text-xs leading-relaxed text-stone-600 dark:text-stone-400">
          Please choose a time zone.
        </p>
      ) : null}
    </div>
  );
}
