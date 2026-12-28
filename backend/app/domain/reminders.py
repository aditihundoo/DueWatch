"""Framework-free reminder timing, eligibility, catch-up and suppression rules.

Offsets are counted from the cutoff's calendar date in the user's time zone.
Each offset is scheduled for 09:00 local on that date, or 09:00 the day before
when 09:00 is not strictly before the cutoff. Catch-ups use the same daytime
window (09:00-21:00 local) and are never scheduled at night or after the cutoff.
A deadline added, moved or caught up after missed runs gets at most one catch-up
stating the actual days left, while future offsets continue normally.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from app.domain.deadlines import DeadlineRuleError, normalize_time_zone

DEFAULT_OFFSETS_DAYS = (30, 14, 7, 3, 1)
DEFAULT_CHANNELS = ("email", "web_push")
VALID_CHANNELS = ("email", "web_push")
INELIGIBLE_OPPORTUNITY_STATUSES = frozenset(
    {"submitted", "result_awaited", "accepted", "rejected", "closed"}
)
REMINDER_START = time(9, 0)
REMINDER_END = time(21, 0)

WordedAs = Literal["deadline", "opening"]

__all__ = [
    "DEFAULT_CHANNELS",
    "DEFAULT_OFFSETS_DAYS",
    "INELIGIBLE_OPPORTUNITY_STATUSES",
    "REMINDER_END",
    "REMINDER_START",
    "VALID_CHANNELS",
    "ExistingReminder",
    "ReminderEligibilityInput",
    "ReminderEntry",
    "ReminderPlan",
    "active_channels",
    "active_offsets",
    "cutoff_local_date",
    "deadline_value",
    "eligibility_reason",
    "is_daytime",
    "is_daytime_in_zone",
    "next_daytime",
    "plan_channel_reminders",
    "schedule_for_offset",
]


@dataclass(frozen=True)
class ReminderEntry:
    offset_days: int
    scheduled_for: datetime
    worded_as: WordedAs
    is_catch_up: bool
    days_left: int


@dataclass(frozen=True)
class ReminderEligibilityInput:
    user_time_zone: str | None
    archived: bool
    opportunity_status: str
    deadline_state: str
    deadline_kind: str
    cutoff_utc: datetime | None
    rule_enabled: bool
    channels: tuple[str, ...]
    offsets_days: tuple[int, ...]
    channel: str | None
    now: datetime
    email_reminders_enabled: bool = True


@dataclass(frozen=True)
class ExistingReminder:
    offset_days: int
    status: str
    scheduled_for: datetime | None = None


@dataclass(frozen=True)
class ReminderPlan:
    create_pending: tuple[ReminderEntry, ...]
    supersede_offsets: tuple[int, ...]


def active_offsets(kind: str, configured_offsets: tuple[int, ...]) -> tuple[int, ...]:
    if kind == "result":
        return ()
    if kind == "opens":
        return (1,)
    offsets = {int(value) for value in configured_offsets if int(value) >= 0}
    return tuple(sorted(offsets, reverse=True))


def active_channels(channels: Sequence[str]) -> tuple[str, ...]:
    result: list[str] = []
    for channel in channels:
        if channel in VALID_CHANNELS and channel not in result:
            result.append(channel)
    return tuple(result)


def _zone(name: str) -> ZoneInfo | None:
    try:
        normalized = normalize_time_zone(name)
    except DeadlineRuleError:
        return None
    return ZoneInfo(normalized) if normalized else None


def deadline_value(
    *,
    kind: str,
    local_year: int | None,
    local_month: int,
    local_day: int,
    local_time: time | None,
    time_zone: str | None,
    utc_instant: datetime | None,
) -> str:
    raw = "|".join(
        (
            kind,
            f"{local_year}-{local_month:02d}-{local_day:02d}",
            local_time.isoformat() if local_time else "date-only",
            time_zone or "",
            utc_instant.astimezone(UTC).isoformat() if utc_instant else "",
        )
    )
    return "dv1:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()


def eligibility_reason(value: ReminderEligibilityInput) -> str | None:
    if _zone(value.user_time_zone or "") is None:
        return "missing_time_zone"
    if value.archived:
        return "archived"
    if value.opportunity_status in INELIGIBLE_OPPORTUNITY_STATUSES:
        return "status_ineligible"
    if value.deadline_state != "confirmed":
        return "unconfirmed"
    if value.deadline_kind == "result":
        return "result_no_reminders"
    if value.cutoff_utc is None:
        return "deadline_incomplete"
    if value.cutoff_utc.astimezone(UTC) <= value.now.astimezone(UTC):
        return "deadline_passed"
    if not value.rule_enabled:
        return "rule_disabled"
    enabled_channels = active_channels(value.channels)
    if not enabled_channels:
        return "no_channels"
    if value.channel is not None:
        if value.channel not in enabled_channels:
            return "channel_disabled"
        if value.channel == "email" and not value.email_reminders_enabled:
            return "email_disabled"
    elif all(
        channel == "email" and not value.email_reminders_enabled for channel in enabled_channels
    ):
        return "email_disabled"
    if not active_offsets(value.deadline_kind, value.offsets_days):
        return "no_offsets"
    return None


def is_daytime(local_now: datetime) -> bool:
    local_clock = local_now.timetz().replace(tzinfo=None)
    return REMINDER_START <= local_clock < REMINDER_END


def is_daytime_in_zone(now: datetime, user_time_zone: str) -> bool:
    zone = _zone(user_time_zone)
    if zone is None:
        return False
    return is_daytime(now.astimezone(zone))


def next_daytime(now: datetime, user_time_zone: str) -> datetime | None:
    zone = _zone(user_time_zone)
    if zone is None:
        return None
    local_now = now.astimezone(zone)
    if is_daytime(local_now):
        return now.astimezone(UTC)
    if local_now.time() < REMINDER_START:
        target_date = local_now.date()
    else:
        target_date = local_now.date() + timedelta(days=1)
    candidate = datetime.combine(target_date, REMINDER_START, tzinfo=zone)
    return candidate.astimezone(UTC)


def schedule_for_offset(
    *, cutoff_utc: datetime, user_time_zone: str, offset_days: int, kind: str
) -> ReminderEntry:
    zone = _zone(user_time_zone)
    if zone is None:
        raise ValueError("user_time_zone is invalid")
    cutoff = cutoff_utc.astimezone(UTC)
    cutoff_local_date = cutoff.astimezone(zone).date()
    target_date = cutoff_local_date - timedelta(days=offset_days)
    candidate = datetime.combine(target_date, REMINDER_START, tzinfo=zone).astimezone(UTC)
    if candidate >= cutoff:
        candidate = datetime.combine(
            target_date - timedelta(days=1), REMINDER_START, tzinfo=zone
        ).astimezone(UTC)
    days_left = (cutoff_local_date - candidate.astimezone(zone).date()).days
    return ReminderEntry(
        offset_days=offset_days,
        scheduled_for=candidate,
        worded_as="opening" if kind == "opens" else "deadline",
        is_catch_up=False,
        days_left=max(days_left, 0),
    )


def _existing_schedule(row: ExistingReminder) -> datetime:
    if row.scheduled_for is None:
        return datetime.min.replace(tzinfo=UTC)
    return row.scheduled_for.astimezone(UTC)


def plan_channel_reminders(
    *,
    kind: str,
    cutoff_utc: datetime,
    user_time_zone: str,
    configured_offsets: tuple[int, ...],
    now: datetime,
    existing: Sequence[ExistingReminder],
) -> ReminderPlan:
    """Plan pending rows for one channel of one confirmed deadline value.

    Future offsets are materialized as pending rows. Elapsed offsets are never
    materialized as a backlog; if any elapsed offset is unhandled, one catch-up
    for the actual days left is planned at the next safe daytime before cutoff.
    Existing overdue pending rows are collapsed to the latest one so missed
    ticks cannot deliver multiple reminders for the same deadline.
    """
    cutoff = cutoff_utc.astimezone(UTC)
    current = now.astimezone(UTC)
    zone = _zone(user_time_zone)
    if zone is None or cutoff <= current:
        return ReminderPlan(create_pending=(), supersede_offsets=())
    offsets = active_offsets(kind, configured_offsets)
    if not offsets:
        return ReminderPlan(create_pending=(), supersede_offsets=())

    entries = {
        offset: schedule_for_offset(
            cutoff_utc=cutoff,
            user_time_zone=user_time_zone,
            offset_days=offset,
            kind=kind,
        )
        for offset in offsets
    }
    existing_by_offset: dict[int, ExistingReminder] = {}
    for row in existing:
        existing_by_offset[row.offset_days] = row
    existing_offsets = set(existing_by_offset)

    pending_due = [
        row
        for row in existing
        if row.status == "pending"
        and row.scheduled_for is not None
        and row.scheduled_for.astimezone(UTC) <= current
    ]
    supersede_offsets: list[int] = []
    if len(pending_due) > 1:
        keep = max(pending_due, key=lambda row: (_existing_schedule(row), -row.offset_days))
        supersede_offsets = sorted(
            row.offset_days for row in pending_due if row.offset_days != keep.offset_days
        )

    planned: dict[int, ReminderEntry] = {}
    for offset in offsets:
        entry = entries[offset]
        if entry.scheduled_for > current and offset not in existing_offsets:
            planned[offset] = entry

    elapsed = [offset for offset in offsets if entries[offset].scheduled_for <= current]
    if elapsed:
        catchup_at = next_daytime(current, user_time_zone)
        catchup_possible = catchup_at is not None and catchup_at < cutoff
        days_left = 0
        if catchup_possible and catchup_at is not None:
            days_left = (cutoff.astimezone(zone).date() - catchup_at.astimezone(zone).date()).days

        served = any(offset in existing_offsets for offset in elapsed)
        if not served:
            served = any(offset not in offsets for offset in existing_offsets)
        if not served and catchup_possible and catchup_at is not None:
            target_row = existing_by_offset.get(days_left)
            if (
                target_row is not None
                and target_row.scheduled_for is not None
                and target_row.scheduled_for.astimezone(UTC) <= catchup_at
            ):
                served = True
            if not served and any(
                entry.offset_days == days_left and entry.scheduled_for <= catchup_at
                for entry in planned.values()
            ):
                served = True

        if (
            not served
            and catchup_possible
            and catchup_at is not None
            and days_left >= 0
            and days_left not in existing_offsets
            and days_left not in planned
        ):
            planned[days_left] = ReminderEntry(
                offset_days=days_left,
                scheduled_for=catchup_at,
                worded_as="opening" if kind == "opens" else "deadline",
                is_catch_up=True,
                days_left=days_left,
            )

    ordered = tuple(
        sorted(planned.values(), key=lambda entry: (entry.scheduled_for, entry.offset_days))
    )
    return ReminderPlan(
        create_pending=ordered,
        supersede_offsets=tuple(supersede_offsets),
    )


def cutoff_local_date(cutoff_utc: datetime, user_time_zone: str) -> date:
    zone = _zone(user_time_zone)
    if zone is None:
        raise ValueError("user_time_zone is invalid")
    return cutoff_utc.astimezone(zone).date()
