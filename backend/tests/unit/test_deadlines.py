"""Unit tests for deadline date, IANA zone and DST rules."""

from __future__ import annotations

from datetime import UTC, datetime, time

import pytest

from app.domain.deadlines import (
    ANYWHERE_ON_EARTH_TIME_ZONE,
    DeadlineRuleError,
    normalize_time_zone,
    requires_time_zone_confirmation,
    resolve_deadline,
    validate_calendar_date,
)


def test_valid_calendar_dates_include_leap_days_and_unknown_year_feb_29() -> None:
    validate_calendar_date(2024, 2, 29)
    validate_calendar_date(2000, 2, 29)
    validate_calendar_date(None, 2, 29)
    validate_calendar_date(2031, 12, 31)
    validate_calendar_date(2031, 4, 30)


@pytest.mark.parametrize(
    ("year", "month", "day"),
    [
        (2025, 2, 29),
        (2100, 2, 29),
        (2031, 2, 30),
        (2031, 4, 31),
        (None, 4, 31),
        (None, 2, 30),
        (2031, 13, 1),
        (2031, 1, 0),
        (2031, 1, 32),
    ],
)
def test_invalid_calendar_dates_are_rejected(year: int | None, month: int, day: int) -> None:
    with pytest.raises(DeadlineRuleError) as exc_info:
        validate_calendar_date(year, month, day)
    assert exc_info.value.code == "invalid_calendar_date"


@pytest.mark.parametrize(
    ("legacy", "current"),
    [
        ("Asia/Calcutta", "Asia/Kolkata"),
        ("Asia/Saigon", "Asia/Ho_Chi_Minh"),
        ("Asia/Katmandu", "Asia/Kathmandu"),
        ("Asia/Rangoon", "Asia/Yangon"),
        ("Europe/Kiev", "Europe/Kyiv"),
        ("Africa/Asmera", "Africa/Asmara"),
        ("America/Buenos_Aires", "America/Argentina/Buenos_Aires"),
        ("America/Catamarca", "America/Argentina/Catamarca"),
        ("America/Coral_Harbour", "America/Atikokan"),
        ("America/Cordoba", "America/Argentina/Cordoba"),
        ("America/Godthab", "America/Nuuk"),
        ("America/Indianapolis", "America/Indiana/Indianapolis"),
        ("America/Jujuy", "America/Argentina/Jujuy"),
        ("America/Louisville", "America/Kentucky/Louisville"),
        ("America/Mendoza", "America/Argentina/Mendoza"),
        ("Atlantic/Faeroe", "Atlantic/Faroe"),
        ("Pacific/Enderbury", "Pacific/Kanton"),
        ("Pacific/Ponape", "Pacific/Pohnpei"),
        ("Pacific/Truk", "Pacific/Chuuk"),
        ("UTC", "Etc/UTC"),
        ("GMT", "Etc/UTC"),
    ],
)
def test_legacy_browser_time_zone_aliases_normalize_to_current_names(
    legacy: str, current: str
) -> None:
    assert normalize_time_zone(legacy) == current


def test_iana_time_zone_validation_and_aoe_flag() -> None:
    assert normalize_time_zone("  Europe/London  ") == "Europe/London"
    assert normalize_time_zone("") is None
    assert normalize_time_zone(None) is None
    assert normalize_time_zone(ANYWHERE_ON_EARTH_TIME_ZONE) == ANYWHERE_ON_EARTH_TIME_ZONE
    assert requires_time_zone_confirmation(ANYWHERE_ON_EARTH_TIME_ZONE) is True
    assert requires_time_zone_confirmation("Europe/London") is False

    with pytest.raises(DeadlineRuleError) as exc_info:
        normalize_time_zone("Mars/Olympus")
    assert exc_info.value.code == "invalid_time_zone"
    assert exc_info.value.field == "time_zone"

    with pytest.raises(DeadlineRuleError) as exc_info:
        normalize_time_zone("A" * 65)
    assert exc_info.value.code == "invalid_time_zone"


def test_resolve_deadline_normalizes_calcutta_to_kolkata() -> None:
    resolved = resolve_deadline(
        local_year=2031,
        local_month=12,
        local_day=27,
        local_time=time(12, 30),
        time_zone="Asia/Calcutta",
        state="confirmed",
    )
    assert resolved.time_zone == "Asia/Kolkata"
    assert resolved.utc_instant == datetime(2031, 12, 27, 7, 0, tzinfo=UTC)


def test_date_only_deadline_uses_source_midnight_and_aoe_offsets() -> None:
    london = resolve_deadline(
        local_year=2031,
        local_month=12,
        local_day=27,
        local_time=None,
        time_zone="Europe/London",
        state="confirmed",
    )
    assert london.local_time is None
    assert london.utc_instant == datetime(2031, 12, 27, 0, 0, tzinfo=UTC)
    assert london.requires_time_zone_confirmation is False

    toronto = resolve_deadline(
        local_year=2031,
        local_month=12,
        local_day=27,
        local_time=None,
        time_zone="America/Toronto",
        state="confirmed",
    )
    assert toronto.utc_instant == datetime(2031, 12, 27, 5, 0, tzinfo=UTC)

    aoe = resolve_deadline(
        local_year=2031,
        local_month=12,
        local_day=27,
        local_time=time(23, 30),
        time_zone=ANYWHERE_ON_EARTH_TIME_ZONE,
        state="confirmed",
    )
    assert aoe.utc_instant == datetime(2031, 12, 28, 11, 30, tzinfo=UTC)
    assert aoe.requires_time_zone_confirmation is True


def test_unknown_year_or_zone_never_guesses_utc_instant() -> None:
    missing_year = resolve_deadline(
        local_year=None,
        local_month=12,
        local_day=27,
        local_time=time(12, 0),
        time_zone="Europe/London",
        state="suggested",
    )
    assert missing_year.utc_instant is None
    assert missing_year.time_zone == "Europe/London"

    missing_zone = resolve_deadline(
        local_year=2031,
        local_month=12,
        local_day=27,
        local_time=time(12, 0),
        time_zone=None,
        state="suggested",
    )
    assert missing_zone.utc_instant is None

    both_missing = resolve_deadline(
        local_year=None,
        local_month=2,
        local_day=29,
        local_time=None,
        time_zone=None,
        state="suggested",
    )
    assert both_missing.utc_instant is None
    assert both_missing.time_zone is None


@pytest.mark.parametrize(
    ("year", "zone", "field"),
    [
        (None, "Europe/London", "local_year"),
        (2031, None, "time_zone"),
    ],
)
def test_confirmed_deadline_requires_year_and_zone(
    year: int | None, zone: str | None, field: str
) -> None:
    with pytest.raises(DeadlineRuleError) as exc_info:
        resolve_deadline(
            local_year=year,
            local_month=12,
            local_day=27,
            local_time=time(12, 0),
            time_zone=zone,
            state="confirmed",
        )
    assert exc_info.value.code == "deadline_confirmation_incomplete"
    assert exc_info.value.field == field


def test_local_time_with_offset_is_rejected() -> None:
    with pytest.raises(DeadlineRuleError) as exc_info:
        resolve_deadline(
            local_year=2031,
            local_month=12,
            local_day=27,
            local_time=time(12, 0, tzinfo=UTC),
            time_zone="Europe/London",
            state="suggested",
        )
    assert exc_info.value.code == "invalid_local_time"


def test_dst_skipped_local_time_is_rejected() -> None:
    for zone, year, month, day in [
        ("America/New_York", 2024, 3, 10),
        ("Europe/London", 2024, 3, 31),
    ]:
        with pytest.raises(DeadlineRuleError) as exc_info:
            resolve_deadline(
                local_year=year,
                local_month=month,
                local_day=day,
                local_time=time(2, 30) if zone == "America/New_York" else time(1, 30),
                time_zone=zone,
                state="confirmed",
            )
        assert exc_info.value.code == "deadline_time_nonexistent"
        assert exc_info.value.field == "local_time"


def test_dst_repeated_local_time_requires_disambiguation_and_preserves_fold() -> None:
    common = {
        "local_year": 2024,
        "local_month": 11,
        "local_day": 3,
        "local_time": time(1, 30),
        "time_zone": "America/New_York",
        "state": "confirmed",
    }
    with pytest.raises(DeadlineRuleError) as exc_info:
        resolve_deadline(**common)  # type: ignore[arg-type]
    assert exc_info.value.code == "deadline_time_ambiguous"
    assert exc_info.value.field == "time_disambiguation"

    earlier = resolve_deadline(**common, time_disambiguation="earlier")  # type: ignore[arg-type]
    later = resolve_deadline(**common, time_disambiguation="later")  # type: ignore[arg-type]
    assert earlier.utc_instant == datetime(2024, 11, 3, 5, 30, tzinfo=UTC)
    assert later.utc_instant == datetime(2024, 11, 3, 6, 30, tzinfo=UTC)

    preserved_earlier = resolve_deadline(**common, existing_utc_instant=earlier.utc_instant)  # type: ignore[arg-type]
    preserved_later = resolve_deadline(**common, existing_utc_instant=later.utc_instant)  # type: ignore[arg-type]
    assert preserved_earlier.utc_instant == earlier.utc_instant
    assert preserved_later.utc_instant == later.utc_instant

    override = resolve_deadline(
        **common,
        time_disambiguation="later",
        existing_utc_instant=earlier.utc_instant,
    )  # type: ignore[arg-type]
    assert override.utc_instant == later.utc_instant

    with pytest.raises(DeadlineRuleError) as exc_info:
        resolve_deadline(**common, existing_utc_instant=datetime(2024, 11, 3, 7, 30, tzinfo=UTC))  # type: ignore[arg-type]
    assert exc_info.value.code == "deadline_time_ambiguous"
