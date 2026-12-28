"""Unit tests for reminder timelines, eligibility and catch-up planning."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, time, timedelta
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from app.db.models import Deadline, Notification, Opportunity, ReminderRule, User
from app.domain.deadlines import resolve_deadline
from app.domain.reminders import (
    DEFAULT_OFFSETS_DAYS,
    ExistingReminder,
    ReminderEligibilityInput,
    active_channels,
    active_offsets,
    deadline_value,
    eligibility_reason,
    is_daytime,
    is_daytime_in_zone,
    next_daytime,
    plan_channel_reminders,
    schedule_for_offset,
)
from app.services.reminders import (
    cancel_pending_email_notifications,
    cancel_pending_notifications,
    send_eligibility_reason,
)

TORONTO = ZoneInfo("America/Toronto")
LONDON = ZoneInfo("Europe/London")
NEW_YORK = ZoneInfo("America/New_York")
USER_ID = UUID("11111111-1111-1111-1111-111111111111")
OPPORTUNITY_ID = UUID("22222222-2222-2222-2222-222222222222")
DEADLINE_ID = UUID("33333333-3333-3333-3333-333333333333")


def test_normal_timeline_uses_09_in_user_zone_and_counts_from_cutoff_date() -> None:
    cutoff = datetime(2031, 1, 20, 17, 0, tzinfo=TORONTO)
    expected = {
        30: datetime(2030, 12, 21, 9, 0, tzinfo=TORONTO),
        14: datetime(2031, 1, 6, 9, 0, tzinfo=TORONTO),
        7: datetime(2031, 1, 13, 9, 0, tzinfo=TORONTO),
        3: datetime(2031, 1, 17, 9, 0, tzinfo=TORONTO),
        1: datetime(2031, 1, 19, 9, 0, tzinfo=TORONTO),
    }
    for offset, scheduled in expected.items():
        entry = schedule_for_offset(
            cutoff_utc=cutoff,
            user_time_zone="America/Toronto",
            offset_days=offset,
            kind="final",
        )
        assert entry.scheduled_for == scheduled
        assert entry.scheduled_for < cutoff
        assert entry.worded_as == "deadline"
        assert entry.days_left == offset


def test_date_only_cutoff_in_source_zone_converts_to_user_zone_date() -> None:
    resolved = resolve_deadline(
        local_year=2031,
        local_month=1,
        local_day=20,
        local_time=None,
        time_zone="Europe/London",
        state="confirmed",
    )
    assert resolved.utc_instant == datetime(2031, 1, 20, 0, 0, tzinfo=UTC)
    cutoff = resolved.utc_instant
    assert cutoff is not None
    london = schedule_for_offset(
        cutoff_utc=cutoff, user_time_zone="Europe/London", offset_days=1, kind="final"
    )
    assert london.scheduled_for == datetime(2031, 1, 19, 9, 0, tzinfo=LONDON)
    # In New York the cutoff's local date is still Jan 19 (19:00 EST), so the
    # one-day reminder is Jan 18 at 09:00 New York.
    new_york = schedule_for_offset(
        cutoff_utc=cutoff, user_time_zone="America/New_York", offset_days=1, kind="final"
    )
    assert new_york.scheduled_for == datetime(2031, 1, 18, 9, 0, tzinfo=NEW_YORK)
    assert new_york.days_left == 1
    assert new_york.scheduled_for < cutoff


def test_dst_and_leap_day_timelines_keep_local_09() -> None:
    cutoff = datetime(2031, 4, 15, 12, 0, tzinfo=LONDON)
    offset30 = schedule_for_offset(
        cutoff_utc=cutoff, user_time_zone="Europe/London", offset_days=30, kind="final"
    )
    offset1 = schedule_for_offset(
        cutoff_utc=cutoff, user_time_zone="Europe/London", offset_days=1, kind="final"
    )
    assert (
        offset30.scheduled_for.astimezone(LONDON).strftime("%Y-%m-%d %H:%M") == "2031-03-16 09:00"
    )
    assert offset30.scheduled_for.astimezone(UTC).hour == 9
    assert offset1.scheduled_for.astimezone(LONDON).strftime("%Y-%m-%d %H:%M") == "2031-04-14 09:00"
    assert offset1.scheduled_for.astimezone(UTC).hour == 8

    leap_cutoff = datetime(2032, 3, 1, 17, 0, tzinfo=LONDON)
    one = schedule_for_offset(
        cutoff_utc=leap_cutoff, user_time_zone="Europe/London", offset_days=1, kind="final"
    )
    three = schedule_for_offset(
        cutoff_utc=leap_cutoff, user_time_zone="Europe/London", offset_days=3, kind="final"
    )
    assert one.scheduled_for.date().isoformat() == "2032-02-29"
    assert three.scheduled_for.date().isoformat() == "2032-02-27"


def test_09_not_before_cutoff_falls_back_to_previous_day_09() -> None:
    cutoff = datetime(2031, 1, 20, 8, 0, tzinfo=TORONTO)
    entry = schedule_for_offset(
        cutoff_utc=cutoff, user_time_zone="America/Toronto", offset_days=0, kind="final"
    )
    assert entry.scheduled_for == datetime(2031, 1, 19, 9, 0, tzinfo=TORONTO)
    assert entry.scheduled_for < cutoff

    later_cutoff = datetime(2031, 1, 20, 17, 0, tzinfo=TORONTO)
    same_day = schedule_for_offset(
        cutoff_utc=later_cutoff, user_time_zone="America/Toronto", offset_days=0, kind="final"
    )
    assert same_day.scheduled_for == datetime(2031, 1, 20, 9, 0, tzinfo=TORONTO)
    assert same_day.scheduled_for < later_cutoff


def test_opens_has_one_day_before_reminder_worded_as_opening() -> None:
    assert active_offsets("opens", DEFAULT_OFFSETS_DAYS) == (1,)
    assert active_offsets("result", DEFAULT_OFFSETS_DAYS) == ()
    cutoff = datetime(2031, 1, 20, 17, 0, tzinfo=TORONTO)
    entry = schedule_for_offset(
        cutoff_utc=cutoff, user_time_zone="America/Toronto", offset_days=1, kind="opens"
    )
    assert entry.scheduled_for == datetime(2031, 1, 19, 9, 0, tzinfo=TORONTO)
    assert entry.worded_as == "opening"

    now = datetime(2031, 1, 19, 10, 0, tzinfo=TORONTO)
    plan = plan_channel_reminders(
        kind="opens",
        cutoff_utc=cutoff,
        user_time_zone="America/Toronto",
        configured_offsets=(30, 14, 7, 3, 1),
        now=now,
        existing=(),
    )
    assert len(plan.create_pending) == 1
    assert plan.create_pending[0].offset_days == 1
    assert plan.create_pending[0].worded_as == "opening"
    assert plan.create_pending[0].is_catch_up is True
    assert plan.create_pending[0].scheduled_for == now


def test_result_kind_has_no_reminder_plan() -> None:
    cutoff = datetime(2031, 1, 20, 17, 0, tzinfo=TORONTO)
    plan = plan_channel_reminders(
        kind="result",
        cutoff_utc=cutoff,
        user_time_zone="America/Toronto",
        configured_offsets=DEFAULT_OFFSETS_DAYS,
        now=datetime(2031, 1, 1, 10, 0, tzinfo=TORONTO),
        existing=(),
    )
    assert plan.create_pending == ()
    assert plan.supersede_offsets == ()


def test_added_five_days_before_skips_elapsed_offsets_and_sends_one_catch_up() -> None:
    cutoff = datetime(2031, 1, 20, 17, 0, tzinfo=TORONTO)
    now = datetime(2031, 1, 15, 10, 0, tzinfo=TORONTO)
    plan = plan_channel_reminders(
        kind="final",
        cutoff_utc=cutoff,
        user_time_zone="America/Toronto",
        configured_offsets=DEFAULT_OFFSETS_DAYS,
        now=now,
        existing=(),
    )
    entries = {entry.offset_days: entry for entry in plan.create_pending}
    assert set(entries) == {5, 3, 1}
    assert entries[5].is_catch_up is True
    assert entries[5].scheduled_for == now
    assert entries[5].days_left == 5
    assert entries[3].is_catch_up is False
    assert entries[3].scheduled_for == datetime(2031, 1, 17, 9, 0, tzinfo=TORONTO)
    assert entries[1].scheduled_for == datetime(2031, 1, 19, 9, 0, tzinfo=TORONTO)


def test_moved_deadline_gets_fresh_value_and_skips_offsets_elapsed_for_new_cutoff() -> None:
    now = datetime(2031, 1, 15, 10, 0, tzinfo=TORONTO)
    old_cutoff = datetime(2031, 1, 20, 17, 0, tzinfo=TORONTO)
    new_cutoff = datetime(2031, 1, 18, 17, 0, tzinfo=TORONTO)
    old_value = deadline_value(
        kind="final",
        local_year=2031,
        local_month=1,
        local_day=20,
        local_time=time(17, 0),
        time_zone="America/Toronto",
        utc_instant=old_cutoff,
    )
    new_value = deadline_value(
        kind="final",
        local_year=2031,
        local_month=1,
        local_day=18,
        local_time=time(17, 0),
        time_zone="America/Toronto",
        utc_instant=new_cutoff,
    )
    assert old_value != new_value

    plan = plan_channel_reminders(
        kind="final",
        cutoff_utc=new_cutoff,
        user_time_zone="America/Toronto",
        configured_offsets=DEFAULT_OFFSETS_DAYS,
        now=now,
        existing=(),
    )
    entries = {entry.offset_days: entry for entry in plan.create_pending}
    # The 3-day offset's 09:00 slot already passed for the new cutoff, so it
    # becomes the catch-up for the actual 3 days left; the 1-day offset remains.
    assert set(entries) == {3, 1}
    assert entries[3].is_catch_up is True
    assert entries[3].scheduled_for == now
    assert entries[3].days_left == 3
    assert entries[1].is_catch_up is False
    assert entries[1].scheduled_for == datetime(2031, 1, 17, 9, 0, tzinfo=TORONTO)


def test_elapsed_offsets_are_not_recreated_after_the_single_catch_up() -> None:
    cutoff = datetime(2031, 1, 20, 17, 0, tzinfo=TORONTO)
    now = datetime(2031, 1, 15, 10, 0, tzinfo=TORONTO)
    first = plan_channel_reminders(
        kind="final",
        cutoff_utc=cutoff,
        user_time_zone="America/Toronto",
        configured_offsets=DEFAULT_OFFSETS_DAYS,
        now=now,
        existing=(),
    )
    existing = tuple(
        ExistingReminder(
            offset_days=entry.offset_days,
            status="pending",
            scheduled_for=entry.scheduled_for,
        )
        for entry in first.create_pending
    )
    second = plan_channel_reminders(
        kind="final",
        cutoff_utc=cutoff,
        user_time_zone="America/Toronto",
        configured_offsets=DEFAULT_OFFSETS_DAYS,
        now=now + timedelta(hours=1),
        existing=existing,
    )
    assert second.create_pending == ()
    assert second.supersede_offsets == ()


def test_night_catch_up_is_scheduled_for_next_local_09_and_then_future_offsets_continue() -> None:
    cutoff = datetime(2031, 1, 20, 17, 0, tzinfo=TORONTO)
    now = datetime(2031, 1, 15, 22, 0, tzinfo=TORONTO)
    assert is_daytime(now) is False
    assert is_daytime_in_zone(datetime(2031, 1, 15, 10, 0, tzinfo=TORONTO), "America/Toronto")
    assert not is_daytime_in_zone(now, "America/Toronto")
    assert not is_daytime_in_zone(datetime(2031, 1, 15, 10, 0, tzinfo=TORONTO), "Not/AZone")
    plan = plan_channel_reminders(
        kind="final",
        cutoff_utc=cutoff,
        user_time_zone="America/Toronto",
        configured_offsets=DEFAULT_OFFSETS_DAYS,
        now=now,
        existing=(),
    )
    entries = {entry.offset_days: entry for entry in plan.create_pending}
    assert set(entries) == {4, 3, 1}
    catch_up = entries[4]
    assert catch_up.is_catch_up is True
    assert catch_up.scheduled_for == datetime(2031, 1, 16, 9, 0, tzinfo=TORONTO)
    assert catch_up.scheduled_for.astimezone(TORONTO).hour == 9
    assert entries[3].scheduled_for == datetime(2031, 1, 17, 9, 0, tzinfo=TORONTO)
    assert entries[1].scheduled_for == datetime(2031, 1, 19, 9, 0, tzinfo=TORONTO)


def test_catch_up_colliding_with_a_future_offset_does_not_create_a_duplicate() -> None:
    cutoff = datetime(2031, 1, 20, 17, 0, tzinfo=TORONTO)
    now = datetime(2031, 1, 16, 22, 0, tzinfo=TORONTO)
    plan = plan_channel_reminders(
        kind="final",
        cutoff_utc=cutoff,
        user_time_zone="America/Toronto",
        configured_offsets=DEFAULT_OFFSETS_DAYS,
        now=now,
        existing=(),
    )
    entries = {entry.offset_days: entry for entry in plan.create_pending}
    assert set(entries) == {3, 1}
    assert entries[3].is_catch_up is False
    assert entries[3].scheduled_for == datetime(2031, 1, 17, 9, 0, tzinfo=TORONTO)


def test_no_catch_up_when_next_daytime_is_not_before_cutoff() -> None:
    cutoff = datetime(2031, 1, 16, 8, 0, tzinfo=TORONTO)
    now = datetime(2031, 1, 15, 23, 0, tzinfo=TORONTO)
    assert next_daytime(now, "America/Toronto") >= cutoff
    plan = plan_channel_reminders(
        kind="final",
        cutoff_utc=cutoff,
        user_time_zone="America/Toronto",
        configured_offsets=DEFAULT_OFFSETS_DAYS,
        now=now,
        existing=(),
    )
    assert plan.create_pending == ()


def test_missed_tick_collapses_overdue_pending_rows_to_one_reminder() -> None:
    cutoff = datetime(2031, 1, 20, 17, 0, tzinfo=TORONTO)
    now = datetime(2031, 1, 19, 10, 0, tzinfo=TORONTO)
    existing = (
        ExistingReminder(30, "sent", datetime(2030, 12, 21, 9, 0, tzinfo=TORONTO)),
        ExistingReminder(14, "sent", datetime(2031, 1, 6, 9, 0, tzinfo=TORONTO)),
        ExistingReminder(7, "pending", datetime(2031, 1, 13, 9, 0, tzinfo=TORONTO)),
        ExistingReminder(3, "pending", datetime(2031, 1, 17, 9, 0, tzinfo=TORONTO)),
        ExistingReminder(1, "pending", datetime(2031, 1, 19, 9, 0, tzinfo=TORONTO)),
    )
    plan = plan_channel_reminders(
        kind="final",
        cutoff_utc=cutoff,
        user_time_zone="America/Toronto",
        configured_offsets=DEFAULT_OFFSETS_DAYS,
        now=now,
        existing=existing,
    )
    assert plan.create_pending == ()
    assert plan.supersede_offsets == (3, 7)


def test_unknown_outcome_row_prevents_automatic_catch_up_duplicate() -> None:
    cutoff = datetime(2031, 1, 20, 17, 0, tzinfo=TORONTO)
    now = datetime(2031, 1, 15, 10, 0, tzinfo=TORONTO)
    existing = (ExistingReminder(30, "failed", datetime(2030, 12, 21, 9, 0, tzinfo=TORONTO)),)
    plan = plan_channel_reminders(
        kind="final",
        cutoff_utc=cutoff,
        user_time_zone="America/Toronto",
        configured_offsets=DEFAULT_OFFSETS_DAYS,
        now=now,
        existing=existing,
    )
    assert all(not entry.is_catch_up for entry in plan.create_pending)
    assert {entry.offset_days for entry in plan.create_pending} == {3, 1}


def test_eligibility_rules_cover_missing_zone_statuses_kinds_and_channels() -> None:
    base = ReminderEligibilityInput(
        user_time_zone="America/Toronto",
        archived=False,
        opportunity_status="interested",
        deadline_state="confirmed",
        deadline_kind="final",
        cutoff_utc=datetime(2031, 1, 20, 22, 0, tzinfo=UTC),
        rule_enabled=True,
        channels=("email", "web_push"),
        offsets_days=DEFAULT_OFFSETS_DAYS,
        channel=None,
        now=datetime(2031, 1, 1, 10, 0, tzinfo=UTC),
    )
    assert eligibility_reason(base) is None
    assert eligibility_reason(replace(base, user_time_zone=None)) == "missing_time_zone"
    assert eligibility_reason(replace(base, user_time_zone="")) == "missing_time_zone"
    assert eligibility_reason(replace(base, archived=True)) == "archived"
    for status in (
        "submitted",
        "result_awaited",
        "accepted",
        "rejected",
        "closed",
    ):
        assert eligibility_reason(replace(base, opportunity_status=status)) == "status_ineligible"
    assert eligibility_reason(replace(base, deadline_state="suggested")) == "unconfirmed"
    assert eligibility_reason(replace(base, deadline_kind="result")) == "result_no_reminders"
    assert eligibility_reason(replace(base, cutoff_utc=None)) == "deadline_incomplete"
    assert (
        eligibility_reason(replace(base, now=datetime(2031, 1, 21, 0, 0, tzinfo=UTC)))
        == "deadline_passed"
    )
    assert eligibility_reason(replace(base, rule_enabled=False)) == "rule_disabled"
    assert eligibility_reason(replace(base, channels=())) == "no_channels"
    assert eligibility_reason(replace(base, channel="web_push", channels=("email",))) == (
        "channel_disabled"
    )
    assert eligibility_reason(replace(base, offsets_days=())) == "no_offsets"
    assert (
        eligibility_reason(replace(base, channel="email", email_reminders_enabled=False))
        == "email_disabled"
    )
    assert (
        eligibility_reason(
            replace(
                base,
                channel="web_push",
                channels=("web_push",),
                email_reminders_enabled=False,
            )
        )
        is None
    )
    assert (
        eligibility_reason(
            replace(
                base,
                channel=None,
                channels=("email",),
                email_reminders_enabled=False,
            )
        )
        == "email_disabled"
    )


def test_active_channels_and_offsets_filter_and_deduplicate() -> None:
    assert active_channels(["email", "email", "unknown", "web_push"]) == (
        "email",
        "web_push",
    )
    assert active_offsets("final", (7, 3, 7)) == (7, 3)
    assert active_offsets("final", (-1,)) == ()


class _ExecuteResult:
    def __init__(self, rowcount: int = 2) -> None:
        self.rowcount = rowcount


class _DeleteSession:
    def __init__(self) -> None:
        self.statements: list[Any] = []

    def execute(self, statement: Any, params: Any = None) -> _ExecuteResult:
        self.statements.append(statement)
        return _ExecuteResult()


def test_cancel_pending_notifications_scopes_user_and_pending_rows() -> None:
    session = _DeleteSession()
    count = cancel_pending_notifications(
        session,  # type: ignore[arg-type]
        user_id=USER_ID,
        opportunity_id=OPPORTUNITY_ID,
        deadline_id=DEADLINE_ID,
    )
    assert count == 2
    compiled = str(session.statements[0])
    assert "DELETE FROM notifications" in compiled
    assert "notifications.status" in compiled
    assert "notifications.user_id" in compiled
    params = session.statements[0].compile().params
    assert "pending" in params.values()
    assert USER_ID in params.values()
    assert OPPORTUNITY_ID in params.values()
    assert DEADLINE_ID in params.values()


def test_cancel_pending_email_notifications_only_targets_pending_email_rows() -> None:
    session = _DeleteSession()
    count = cancel_pending_email_notifications(
        session,  # type: ignore[arg-type]
        user_id=USER_ID,
    )
    assert count == 2
    compiled = str(session.statements[0])
    assert "DELETE FROM notifications" in compiled
    assert "notifications.channel" in compiled
    assert "notifications.status" in compiled
    params = session.statements[0].compile().params
    assert "pending" in params.values()
    assert "email" in params.values()
    assert "web_push" not in params.values()
    assert USER_ID in params.values()


class _FirstResult:
    def __init__(self, row: Any) -> None:
        self._row = row

    def first(self) -> Any:
        return self._row


class _RowSession:
    def __init__(self, row: Any) -> None:
        self._row = row

    def execute(self, statement: Any, params: Any = None) -> _FirstResult:
        return _FirstResult(self._row)


def _models(
    *,
    status: str = "interested",
    user_zone: str | None = "America/Toronto",
    rule_enabled: bool = True,
    channels: list[str] | None = None,
) -> tuple[Deadline, Opportunity, User, ReminderRule]:
    now = datetime(2031, 1, 1, 10, 0, tzinfo=UTC)
    user = User(
        id=USER_ID,
        google_sub="sub",
        email="person@example.test",
        display_name=None,
        avatar_url=None,
        time_zone=user_zone,
        calendar_token_hash=None,
        created_at=now,
        updated_at=now,
    )
    opportunity = Opportunity(
        id=OPPORTUNITY_ID,
        user_id=USER_ID,
        title="Programme",
        organisation=None,
        type=None,
        status=status,
        tags=[],
        notes=None,
        source_url=None,
        archived_at=None,
        created_at=now,
        updated_at=now,
    )
    deadline = Deadline(
        id=DEADLINE_ID,
        user_id=USER_ID,
        opportunity_id=OPPORTUNITY_ID,
        kind="final",
        local_year=2031,
        local_month=1,
        local_day=20,
        local_time=time(17, 0),
        time_zone="America/Toronto",
        utc_instant=datetime(2031, 1, 20, 22, 0, tzinfo=UTC),
        state="confirmed",
        source_snippet=None,
        created_at=now,
        updated_at=now,
    )
    rule = ReminderRule(
        id=uuid4(),
        user_id=USER_ID,
        opportunity_id=OPPORTUNITY_ID,
        offsets_days=list(DEFAULT_OFFSETS_DAYS),
        channels=channels or ["email", "web_push"],
        enabled=rule_enabled,
        created_at=now,
        updated_at=now,
    )
    return deadline, opportunity, user, rule


def _notification(value: str, channel: str = "email") -> Notification:
    now = datetime(2031, 1, 15, 10, 0, tzinfo=UTC)
    return Notification(
        id=uuid4(),
        user_id=USER_ID,
        opportunity_id=OPPORTUNITY_ID,
        deadline_id=DEADLINE_ID,
        deadline_value=value,
        offset_days=5,
        channel=channel,
        status="pending",
        scheduled_for=now,
        sent_at=None,
        last_error_code=None,
        created_at=now,
        updated_at=now,
    )


def test_send_eligibility_rechecks_live_deadline_opportunity_rule_and_channel() -> None:
    deadline, opportunity, user, rule = _models()
    value = deadline_value(
        kind=deadline.kind,
        local_year=deadline.local_year,
        local_month=deadline.local_month,
        local_day=deadline.local_day,
        local_time=deadline.local_time,
        time_zone=deadline.time_zone,
        utc_instant=deadline.utc_instant,
    )
    # 15:00 UTC is 10:00 in Toronto: due and inside the daytime window.
    now = datetime(2031, 1, 15, 15, 0, tzinfo=UTC)
    notification = _notification(value)
    assert (
        send_eligibility_reason(
            _RowSession((deadline, opportunity, user, rule)),  # type: ignore[arg-type]
            notification=notification,
            now=now,
        )
        is None
    )
    assert (
        send_eligibility_reason(
            _RowSession((deadline, opportunity, user, rule)),  # type: ignore[arg-type]
            notification=notification,
            now=datetime(2031, 1, 15, 10, 0, tzinfo=UTC),
        )
        == "outside_daytime"
    )
    early = _notification(value)
    early.scheduled_for = datetime(2031, 1, 15, 16, 0, tzinfo=UTC)
    assert (
        send_eligibility_reason(
            _RowSession((deadline, opportunity, user, rule)),  # type: ignore[arg-type]
            notification=early,
            now=now,
        )
        == "not_due"
    )
    sent = _notification(value)
    sent.status = "sent"
    assert (
        send_eligibility_reason(
            _RowSession((deadline, opportunity, user, rule)),  # type: ignore[arg-type]
            notification=sent,
            now=now,
        )
        == "notification_not_pending"
    )

    _, submitted, _, _ = _models(status="submitted")
    assert (
        send_eligibility_reason(
            _RowSession((deadline, submitted, user, rule)),  # type: ignore[arg-type]
            notification=notification,
            now=now,
        )
        == "status_ineligible"
    )
    disabled_channel = _notification(value, channel="web_push")
    _, _, _, email_only = _models(channels=["email"])
    assert (
        send_eligibility_reason(
            _RowSession((deadline, opportunity, user, email_only)),  # type: ignore[arg-type]
            notification=disabled_channel,
            now=now,
        )
        == "channel_disabled"
    )
    assert (
        send_eligibility_reason(
            _RowSession((deadline, opportunity, user, rule)),  # type: ignore[arg-type]
            notification=_notification("stale-value"),
            now=now,
        )
        == "deadline_changed"
    )
    assert (
        send_eligibility_reason(
            _RowSession(None),  # type: ignore[arg-type]
            notification=notification,
            now=now,
        )
        == "deadline_missing"
    )
    no_zone_deadline, no_zone_opp, no_zone_user, no_zone_rule = _models(user_zone=None)
    assert (
        send_eligibility_reason(
            _RowSession((no_zone_deadline, no_zone_opp, no_zone_user, no_zone_rule)),  # type: ignore[arg-type]
            notification=notification,
            now=now,
        )
        == "missing_time_zone"
    )
