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

function isIntlSupportedTimeZone(zone: string): boolean {
  try {
    new Intl.DateTimeFormat("en-US", { timeZone: zone });
    return true;
  } catch {
    return false;
  }
}

function indiaTimeZone(supported: readonly string[]): string {
  if (supported.includes("Asia/Kolkata")) {
    return "Asia/Kolkata";
  }
  if (supported.includes("Asia/Calcutta")) {
    return "Asia/Calcutta";
  }
  if (isIntlSupportedTimeZone("Asia/Kolkata")) {
    return "Asia/Kolkata";
  }
  if (isIntlSupportedTimeZone("Asia/Calcutta")) {
    return "Asia/Calcutta";
  }
  return "Asia/Kolkata";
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
  const { city, region } = parseTimeZone(zone);
  return region ? `${city} (${region})` : city;
}

function commonTimeZoneOptionsFor(supported: readonly string[]): TimeZoneOption[] {
  const india = indiaTimeZone(supported);
  return [
    { label: "UTC", value: "Etc/UTC" },
    { label: "GMT", value: "Etc/UTC" },
    { label: "Anywhere on Earth (UTC\u221212)", value: "Etc/GMT+12" },
    { label: "Central European, CET/CEST", value: "Europe/Madrid" },
    { label: "UK time", value: "Europe/London" },
    { label: "India, IST", value: india },
  ];
}

function cityTimeZoneOptionsFor(
  common: readonly TimeZoneOption[],
  supported: readonly string[],
): TimeZoneOption[] {
  const commonValues = new Set(common.map((option) => option.value));
  const seen = new Set<string>();
  return supported
    .filter((zone) => {
      if (commonValues.has(zone) || seen.has(zone)) {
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

export function commonTimeZoneOptions(): TimeZoneOption[] {
  return commonTimeZoneOptionsFor(supportedTimeZones());
}

export function cityTimeZoneOptions(common: readonly TimeZoneOption[]): TimeZoneOption[] {
  return cityTimeZoneOptionsFor(common, supportedTimeZones());
}

export function buildTimeZoneOptions(): { common: TimeZoneOption[]; cities: TimeZoneOption[] } {
  const supported = supportedTimeZones();
  const common = commonTimeZoneOptionsFor(supported);
  return { common, cities: cityTimeZoneOptionsFor(common, supported) };
}
