import { normalizeTimeZone } from "../../lib/timeZones";

export interface TimeZoneOption {
  label: string;
  value: string;
}

interface ParsedTimeZone {
  city: string;
  region: string;
}

type IntlWithSupportedValues = typeof Intl & {
  supportedValuesOf?: (key: string) => string[];
};

function supportedTimeZones(): string[] {
  const intl = Intl as IntlWithSupportedValues;
  if (typeof intl.supportedValuesOf !== "function") {
    return [];
  }
  try {
    return intl.supportedValuesOf("timeZone");
  } catch {
    return [];
  }
}

function parseTimeZone(zone: string): ParsedTimeZone {
  const parts = zone.split("/");
  if (parts.length < 2) {
    return { city: zone.replace(/_/g, " "), region: "" };
  }
  const rawCity = parts[parts.length - 1] ?? zone;
  return {
    city: rawCity.replace(/_/g, " "),
    region: parts.slice(0, -1).join("/").replace(/_/g, " "),
  };
}

export function formatTimeZoneCityLabel(zone: string): string {
  const { city, region } = parseTimeZone(normalizeTimeZone(zone));
  return region ? `${city} (${region})` : city;
}

export function commonTimeZoneOptions(): TimeZoneOption[] {
  return [
    { label: "UTC", value: "Etc/UTC" },
    { label: "GMT", value: "Etc/UTC" },
    { label: "Anywhere on Earth (UTC\u221212)", value: "Etc/GMT+12" },
    { label: "Central European, CET/CEST", value: "Europe/Madrid" },
    { label: "UK time", value: "Europe/London" },
    { label: "India, IST", value: "Asia/Kolkata" },
  ];
}

export function cityTimeZoneOptions(common: readonly TimeZoneOption[]): TimeZoneOption[] {
  const commonValues = new Set(common.map((option) => normalizeTimeZone(option.value)));
  const seen = new Set<string>();
  return supportedTimeZones()
    .map((zone) => normalizeTimeZone(zone))
    .filter((zone) => {
      if (!zone || commonValues.has(zone) || seen.has(zone)) {
        return false;
      }
      seen.add(zone);
      return true;
    })
    .map((zone) => ({ zone, ...parseTimeZone(zone) }))
    .sort(
      (a, b) =>
        a.city.localeCompare(b.city, undefined, { sensitivity: "base" }) ||
        a.region.localeCompare(b.region, undefined, { sensitivity: "base" }) ||
        a.zone.localeCompare(b.zone),
    )
    .map(({ zone }) => ({ label: formatTimeZoneCityLabel(zone), value: zone }));
}

export function buildTimeZoneOptions(): { common: TimeZoneOption[]; cities: TimeZoneOption[] } {
  const common = commonTimeZoneOptions();
  return { common, cities: cityTimeZoneOptions(common) };
}

export { normalizeTimeZone };
