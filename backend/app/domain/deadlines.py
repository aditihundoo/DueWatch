"""Framework-free deadline date, IANA time-zone and DST rules.

Deadlines store a local calendar date, an optional local time and an optional
IANA zone. A UTC instant is computed only when the year and zone are known;
unknown values stay ``None`` and are never guessed. Date-only deadlines use
``00:00`` in the source zone as their conservative cutoff. Local times skipped
by a DST transition are rejected, and repeated local times require an explicit
``earlier`` or ``later`` choice.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

ANYWHERE_ON_EARTH_TIME_ZONE = "Etc/GMT+12"
DEADLINE_KINDS = ("opens", "early", "final", "documents", "result")
DEADLINE_STATES = ("suggested", "confirmed")

# Legacy identifiers still emitted by browser Intl APIs (and old saved rows),
# mapped to the current IANA names stored in the database.
TIME_ZONE_ALIASES: dict[str, str] = {
    "Africa/Asmera": "Africa/Asmara",
    "America/Buenos_Aires": "America/Argentina/Buenos_Aires",
    "America/Catamarca": "America/Argentina/Catamarca",
    "America/Coral_Harbour": "America/Atikokan",
    "America/Cordoba": "America/Argentina/Cordoba",
    "America/Godthab": "America/Nuuk",
    "America/Indianapolis": "America/Indiana/Indianapolis",
    "America/Jujuy": "America/Argentina/Jujuy",
    "America/Louisville": "America/Kentucky/Louisville",
    "America/Mendoza": "America/Argentina/Mendoza",
    "Asia/Calcutta": "Asia/Kolkata",
    "Asia/Katmandu": "Asia/Kathmandu",
    "Asia/Rangoon": "Asia/Yangon",
    "Asia/Saigon": "Asia/Ho_Chi_Minh",
    "Atlantic/Faeroe": "Atlantic/Faroe",
    "Europe/Kiev": "Europe/Kyiv",
    "GMT": "Etc/UTC",
    "Pacific/Enderbury": "Pacific/Kanton",
    "Pacific/Ponape": "Pacific/Pohnpei",
    "Pacific/Truk": "Pacific/Chuuk",
    "UTC": "Etc/UTC",
}

DeadlineKind = Literal["opens", "early", "final", "documents", "result"]
DeadlineState = Literal["suggested", "confirmed"]
TimeDisambiguation = Literal["earlier", "later"]


class DeadlineRuleError(ValueError):
    """A deadline violates calendar, time-zone, DST or confirmation rules."""

    def __init__(self, *, code: str, message: str, field: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.field = field


@dataclass(frozen=True)
class ResolvedDeadline:
    local_year: int | None
    local_month: int
    local_day: int
    local_time: time | None
    time_zone: str | None
    state: DeadlineState
    utc_instant: datetime | None
    requires_time_zone_confirmation: bool


def requires_time_zone_confirmation(time_zone: str | None) -> bool:
    """Flag the Anywhere on Earth zone explicitly for user confirmation."""
    return time_zone == ANYWHERE_ON_EARTH_TIME_ZONE


def normalize_time_zone(value: str | None) -> str | None:
    """Validate and trim an IANA zone name, keeping blank values as ``None``."""
    if value is None:
        return None
    candidate = value.strip()
    if not candidate:
        return None
    candidate = TIME_ZONE_ALIASES.get(candidate, candidate)
    if len(candidate) > 64:
        raise DeadlineRuleError(
            code="invalid_time_zone",
            message="time_zone must be a valid IANA time zone name.",
            field="time_zone",
        )
    try:
        ZoneInfo(candidate)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise DeadlineRuleError(
            code="invalid_time_zone",
            message="time_zone must be a valid IANA time zone name.",
            field="time_zone",
        ) from exc
    return candidate


def validate_calendar_date(local_year: int | None, local_month: int, local_day: int) -> None:
    """Reject impossible calendar dates; unknown years allow a generic Feb 29."""
    if not 1 <= local_month <= 12:
        raise DeadlineRuleError(
            code="invalid_calendar_date",
            message="local_month and local_day must form a valid calendar date.",
            field="local_month",
        )
    if local_year is not None:
        if not 1 <= local_year <= 9999:
            raise DeadlineRuleError(
                code="invalid_calendar_date",
                message="local_year must be between 1 and 9999.",
                field="local_year",
            )
        try:
            date(local_year, local_month, local_day)
        except ValueError as exc:
            raise DeadlineRuleError(
                code="invalid_calendar_date",
                message="local_month and local_day must form a valid calendar date.",
                field="local_day",
            ) from exc
        return

    max_day = 29 if local_month == 2 else 30 if local_month in (4, 6, 9, 11) else 31
    if not 1 <= local_day <= max_day:
        raise DeadlineRuleError(
            code="invalid_calendar_date",
            message="local_month and local_day must form a valid calendar date.",
            field="local_day",
        )


def _wall_clock_tuple(value: datetime) -> tuple[int, int, int, int, int, int, int]:
    return (
        value.year,
        value.month,
        value.day,
        value.hour,
        value.minute,
        value.second,
        value.microsecond,
    )


def resolve_deadline(
    *,
    local_year: int | None,
    local_month: int,
    local_day: int,
    local_time: time | None,
    time_zone: str | None,
    state: str,
    time_disambiguation: TimeDisambiguation | None = None,
    existing_utc_instant: datetime | None = None,
) -> ResolvedDeadline:
    """Validate a deadline and compute its UTC instant without guessing.

    ``existing_utc_instant`` lets an update preserve the already-chosen fold for
    an ambiguous local time when the local date/time/zone did not change.
    """
    if state not in DEADLINE_STATES:
        raise DeadlineRuleError(
            code="invalid_deadline_state",
            message="state must be 'suggested' or 'confirmed'.",
            field="state",
        )
    resolved_state: DeadlineState = "confirmed" if state == "confirmed" else "suggested"
    if local_time is not None and local_time.tzinfo is not None:
        raise DeadlineRuleError(
            code="invalid_local_time",
            message="local_time must not include a UTC offset or time zone.",
            field="local_time",
        )

    validate_calendar_date(local_year, local_month, local_day)
    normalized_zone = normalize_time_zone(time_zone)

    utc_instant: datetime | None = None
    if local_year is not None and normalized_zone is not None:
        zone = ZoneInfo(normalized_zone)
        wall_time = local_time or time(0, 0)
        naive = datetime(
            local_year,
            local_month,
            local_day,
            wall_time.hour,
            wall_time.minute,
            wall_time.second,
            wall_time.microsecond,
        )
        earlier_local = naive.replace(tzinfo=zone, fold=0)
        later_local = naive.replace(tzinfo=zone, fold=1)
        earlier_utc = earlier_local.astimezone(UTC)
        later_utc = later_local.astimezone(UTC)

        # A skipped (spring-forward) wall time does not round-trip.
        if _wall_clock_tuple(earlier_utc.astimezone(zone)) != _wall_clock_tuple(naive):
            raise DeadlineRuleError(
                code="deadline_time_nonexistent",
                message=(
                    "Local time does not exist in that time zone because of a "
                    "daylight-saving transition."
                ),
                field="local_time",
            )

        if earlier_utc != later_utc:
            if time_disambiguation == "earlier":
                utc_instant = earlier_utc
            elif time_disambiguation == "later":
                utc_instant = later_utc
            elif existing_utc_instant is not None:
                existing = existing_utc_instant.astimezone(UTC)
                if existing == earlier_utc:
                    utc_instant = earlier_utc
                elif existing == later_utc:
                    utc_instant = later_utc
                else:
                    raise DeadlineRuleError(
                        code="deadline_time_ambiguous",
                        message=(
                            "Local time occurs twice in that time zone because of "
                            "daylight saving. Set time_disambiguation to 'earlier' or 'later'."
                        ),
                        field="time_disambiguation",
                    )
            else:
                raise DeadlineRuleError(
                    code="deadline_time_ambiguous",
                    message=(
                        "Local time occurs twice in that time zone because of daylight "
                        "saving. Set time_disambiguation to 'earlier' or 'later'."
                    ),
                    field="time_disambiguation",
                )
        else:
            utc_instant = earlier_utc

    if resolved_state == "confirmed":
        missing: list[str] = []
        if local_year is None:
            missing.append("local_year")
        if normalized_zone is None:
            missing.append("time_zone")
        if utc_instant is None:
            missing.append("utc_instant")
        if missing:
            raise DeadlineRuleError(
                code="deadline_confirmation_incomplete",
                message=(
                    "Confirmed deadlines require local_year, time_zone, and a computable "
                    "UTC instant."
                ),
                field=missing[0],
            )

    return ResolvedDeadline(
        local_year=local_year,
        local_month=local_month,
        local_day=local_day,
        local_time=local_time,
        time_zone=normalized_zone,
        state=resolved_state,
        utc_instant=utc_instant,
        requires_time_zone_confirmation=requires_time_zone_confirmation(normalized_zone),
    )
