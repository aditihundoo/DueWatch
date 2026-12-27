"""Reminder eligibility, pending-row planning, cancellation and bounded scans.

Reminder jobs materialize ``notifications`` rows only; provider dispatch arrives
in later Phase 2 steps. Mutations cancel pending rows, scans re-check live
eligibility, and catch-ups never create a backlog or schedule night delivery.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, cast
from uuid import UUID

from sqlalchemy import and_, delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session as ORMSession

from app.db.models import Deadline, Job, Notification, Opportunity, ReminderRule, User
from app.domain.reminders import (
    DEFAULT_CHANNELS,
    DEFAULT_OFFSETS_DAYS,
    VALID_CHANNELS,
    ExistingReminder,
    ReminderEligibilityInput,
    active_channels,
    deadline_value,
    eligibility_reason,
    is_daytime_in_zone,
    plan_channel_reminders,
)

if TYPE_CHECKING:
    from app.services.jobs import JobContext

logger = logging.getLogger(__name__)

REMINDER_SCAN_JOB_TYPE = "reminder_scan"
REMINDER_SCAN_BATCH_SIZE = 100
SUPERSEDED_BY_CATCH_UP = "superseded_by_catch_up"


@dataclass(frozen=True)
class DeadlinePlanResult:
    created: int = 0
    superseded: int = 0
    ineligible_reason: str | None = None


@dataclass(frozen=True)
class ReminderScanBatch:
    processed: int
    created: int
    superseded: int
    next_after_id: UUID | None


def _rule_config(
    rule: ReminderRule | None,
) -> tuple[bool, tuple[int, ...], tuple[str, ...]]:
    if rule is None:
        return True, DEFAULT_OFFSETS_DAYS, DEFAULT_CHANNELS
    offsets = tuple(
        value
        for value in rule.offsets_days
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0
    )
    raw_channels = tuple(value for value in rule.channels if isinstance(value, str))
    return bool(rule.enabled), offsets, active_channels(raw_channels)


def _eligibility_input(
    *,
    deadline: Deadline,
    opportunity: Opportunity,
    user: User,
    rule: ReminderRule | None,
    channel: str | None,
    now: datetime,
) -> ReminderEligibilityInput:
    rule_enabled, offsets, channels = _rule_config(rule)
    return ReminderEligibilityInput(
        user_time_zone=user.time_zone,
        archived=opportunity.archived_at is not None,
        opportunity_status=opportunity.status,
        deadline_state=deadline.state,
        deadline_kind=deadline.kind,
        cutoff_utc=deadline.utc_instant,
        rule_enabled=rule_enabled,
        channels=channels,
        offsets_days=offsets,
        channel=channel,
        now=now,
    )


def cancel_pending_notifications(
    db: ORMSession,
    *,
    user_id: UUID,
    opportunity_id: UUID | None = None,
    deadline_id: UUID | None = None,
) -> int:
    """Delete unsent pending rows for an edited/archived/deleted record.

    The caller owns the surrounding transaction, so cancellation commits or
    rolls back with the mutation that triggered it.
    """
    statement = delete(Notification).where(
        Notification.user_id == user_id,
        Notification.status == "pending",
    )
    if opportunity_id is not None:
        statement = statement.where(Notification.opportunity_id == opportunity_id)
    if deadline_id is not None:
        statement = statement.where(Notification.deadline_id == deadline_id)
    result = cast(CursorResult[Any], db.execute(statement))
    return int(result.rowcount or 0)


def _insert_pending_notification(
    db: ORMSession,
    *,
    user_id: UUID,
    opportunity_id: UUID,
    deadline_id: UUID,
    value: str,
    offset_days: int,
    channel: str,
    scheduled_for: datetime,
) -> bool:
    statement = (
        pg_insert(Notification)
        .values(
            user_id=user_id,
            opportunity_id=opportunity_id,
            deadline_id=deadline_id,
            deadline_value=value,
            offset_days=offset_days,
            channel=channel,
            status="pending",
            scheduled_for=scheduled_for,
        )
        .on_conflict_do_nothing(constraint="uq_notifications_idempotency")
        # Check the inserted row itself; SQLAlchemy/psycopg closes the cursor
        # before rowcount is read, which resets rowcount to -1 even on insert.
        .returning(Notification.id)
    )
    return db.execute(statement).scalar_one_or_none() is not None


def plan_deadline_notifications(
    db: ORMSession,
    *,
    deadline: Deadline,
    opportunity: Opportunity,
    user: User,
    rule: ReminderRule | None,
    now: datetime,
) -> DeadlinePlanResult:
    """Create/refresh pending rows for one live deadline and channel."""
    current = now.astimezone(UTC)
    base_reason = eligibility_reason(
        _eligibility_input(
            deadline=deadline,
            opportunity=opportunity,
            user=user,
            rule=rule,
            channel=None,
            now=current,
        )
    )
    if base_reason is not None:
        cancel_pending_notifications(db, user_id=deadline.user_id, deadline_id=deadline.id)
        return DeadlinePlanResult(ineligible_reason=base_reason)

    cutoff = deadline.utc_instant
    if cutoff is None:
        return DeadlinePlanResult(ineligible_reason="deadline_incomplete")
    value = deadline_value(
        kind=deadline.kind,
        local_year=deadline.local_year,
        local_month=deadline.local_month,
        local_day=deadline.local_day,
        local_time=deadline.local_time,
        time_zone=deadline.time_zone,
        utc_instant=cutoff,
    )
    rule_enabled, offsets, enabled_channels = _rule_config(rule)
    if not rule_enabled or not enabled_channels:
        cancel_pending_notifications(db, user_id=deadline.user_id, deadline_id=deadline.id)
        return DeadlinePlanResult(
            ineligible_reason="rule_disabled" if not rule_enabled else "no_channels"
        )

    # Editing/moving leaves old pending values behind only if a mutation missed
    # cleanup; never send stale content.
    db.execute(
        delete(Notification).where(
            Notification.user_id == deadline.user_id,
            Notification.deadline_id == deadline.id,
            Notification.status == "pending",
            Notification.deadline_value != value,
        )
    )

    for channel in VALID_CHANNELS:
        if channel in enabled_channels:
            continue
        db.execute(
            delete(Notification).where(
                Notification.user_id == deadline.user_id,
                Notification.deadline_id == deadline.id,
                Notification.channel == channel,
                Notification.status == "pending",
            )
        )

    rows = list(
        db.scalars(
            select(Notification).where(
                Notification.user_id == deadline.user_id,
                Notification.deadline_id == deadline.id,
                Notification.deadline_value == value,
            )
        ).all()
    )
    by_channel: dict[str, list[Notification]] = {}
    for row in rows:
        by_channel.setdefault(row.channel, []).append(row)

    created = 0
    superseded = 0
    user_zone = user.time_zone or ""
    for channel in enabled_channels:
        channel_reason = eligibility_reason(
            _eligibility_input(
                deadline=deadline,
                opportunity=opportunity,
                user=user,
                rule=rule,
                channel=channel,
                now=current,
            )
        )
        if channel_reason is not None:
            db.execute(
                delete(Notification).where(
                    Notification.user_id == deadline.user_id,
                    Notification.deadline_id == deadline.id,
                    Notification.channel == channel,
                    Notification.status == "pending",
                )
            )
            continue

        existing = [
            ExistingReminder(
                offset_days=row.offset_days,
                status=row.status,
                scheduled_for=row.scheduled_for,
            )
            for row in by_channel.get(channel, [])
        ]
        plan = plan_channel_reminders(
            kind=deadline.kind,
            cutoff_utc=cutoff,
            user_time_zone=user_zone,
            configured_offsets=offsets,
            now=current,
            existing=existing,
        )
        if plan.supersede_offsets:
            result = cast(
                CursorResult[Any],
                db.execute(
                    update(Notification)
                    .where(
                        Notification.user_id == deadline.user_id,
                        Notification.deadline_id == deadline.id,
                        Notification.deadline_value == value,
                        Notification.channel == channel,
                        Notification.status == "pending",
                        Notification.offset_days.in_(plan.supersede_offsets),
                    )
                    .values(
                        status="skipped",
                        last_error_code=SUPERSEDED_BY_CATCH_UP,
                        updated_at=func.now(),
                    )
                ),
            )
            superseded += int(result.rowcount or 0)
        for entry in plan.create_pending:
            if _insert_pending_notification(
                db,
                user_id=deadline.user_id,
                opportunity_id=deadline.opportunity_id,
                deadline_id=deadline.id,
                value=value,
                offset_days=entry.offset_days,
                channel=channel,
                scheduled_for=entry.scheduled_for,
            ):
                created += 1

    return DeadlinePlanResult(
        created=created,
        superseded=superseded,
    )


def _deadline_query_after(after_id: UUID | None) -> Any:
    statement = (
        select(Deadline, Opportunity, User, ReminderRule)
        .join(
            Opportunity,
            and_(
                Opportunity.id == Deadline.opportunity_id,
                Opportunity.user_id == Deadline.user_id,
            ),
        )
        .join(User, User.id == Deadline.user_id)
        .outerjoin(
            ReminderRule,
            and_(
                ReminderRule.opportunity_id == Opportunity.id,
                ReminderRule.user_id == Opportunity.user_id,
            ),
        )
        .where(Deadline.state == "confirmed")
        .order_by(Deadline.id.asc())
    )
    if after_id is not None:
        statement = statement.where(Deadline.id > after_id)
    return statement


def scan_deadlines_batch(
    db: ORMSession,
    *,
    after_id: UUID | None = None,
    now: datetime | None = None,
    batch_size: int | None = None,
) -> ReminderScanBatch:
    """Plan a keyset-paginated batch of confirmed deadlines.

    Returns the cursor for a continuation job when more rows remain, so every
    user's deadlines are eventually visited in bounded batches.
    """
    limit = REMINDER_SCAN_BATCH_SIZE if batch_size is None else batch_size
    if limit < 1:
        raise ValueError("batch_size must be at least 1")
    current = (now or datetime.now(UTC)).astimezone(UTC)
    statement = _deadline_query_after(after_id).limit(limit + 1)
    rows = list(db.execute(statement).all())
    has_more = len(rows) > limit
    rows = rows[:limit]
    created = 0
    superseded = 0
    for row in rows:
        deadline = row[0]
        opportunity = row[1]
        user = row[2]
        rule = row[3]
        outcome = plan_deadline_notifications(
            db,
            deadline=deadline,
            opportunity=opportunity,
            user=user,
            rule=rule,
            now=current,
        )
        created += outcome.created
        superseded += outcome.superseded
    next_after_id: UUID | None = None
    if has_more and rows:
        next_after_id = cast(Deadline, rows[-1][0]).id
    return ReminderScanBatch(
        processed=len(rows),
        created=created,
        superseded=superseded,
        next_after_id=next_after_id,
    )


def _enqueue_scan_job(db: ORMSession, *, key: str, payload: dict[str, Any]) -> None:
    statement = (
        pg_insert(Job)
        .values(
            type=REMINDER_SCAN_JOB_TYPE,
            payload=payload,
            idempotency_key=key,
            status="queued",
            attempts=0,
            max_attempts=5,
            run_after=func.now(),
        )
        .on_conflict_do_nothing(index_elements=["idempotency_key"])
    )
    db.execute(statement)


def enqueue_hourly_reminder_scan(db: ORMSession, *, now: datetime | None = None) -> str:
    """Idempotently enqueue the hourly root reminder scan job."""
    current = (now or datetime.now(UTC)).astimezone(UTC)
    cycle = f"reminder_scan:{current.strftime('%Y%m%d%H')}"
    _enqueue_scan_job(db, key=cycle, payload={"cycle": cycle})
    return cycle


def handle_reminder_scan(db: ORMSession, context: JobContext) -> None:
    now = datetime.now(UTC)
    cycle_raw = context.payload.get("cycle")
    cycle = cycle_raw if isinstance(cycle_raw, str) and cycle_raw else None
    after_raw = context.payload.get("after_id")
    after_id: UUID | None = None
    if isinstance(after_raw, str) and after_raw:
        after_id = UUID(after_raw)
    result = scan_deadlines_batch(db, after_id=after_id, now=now)
    logger.info(
        "reminder_scan processed=%d created=%d superseded=%d",
        result.processed,
        result.created,
        result.superseded,
    )
    if result.next_after_id is not None:
        cursor = str(result.next_after_id)
        continuation_cycle = cycle or f"reminder_scan:{now.strftime('%Y%m%d%H')}"
        payload: dict[str, Any] = {
            "cycle": continuation_cycle,
            "after_id": cursor,
        }
        _enqueue_scan_job(
            db,
            key=f"{continuation_cycle}:after:{cursor}",
            payload=payload,
        )


def send_eligibility_reason(
    db: ORMSession, *, notification: Notification, now: datetime
) -> str | None:
    """Re-check live eligibility immediately before any provider dispatch."""
    if notification.status != "pending":
        return "notification_not_pending"
    current = now.astimezone(UTC)
    if notification.scheduled_for is None or notification.scheduled_for.astimezone(UTC) > current:
        return "not_due"
    row = db.execute(
        select(Deadline, Opportunity, User, ReminderRule)
        .join(
            Opportunity,
            and_(
                Opportunity.id == Deadline.opportunity_id,
                Opportunity.user_id == Deadline.user_id,
            ),
        )
        .join(User, User.id == Deadline.user_id)
        .outerjoin(
            ReminderRule,
            and_(
                ReminderRule.opportunity_id == Opportunity.id,
                ReminderRule.user_id == Opportunity.user_id,
            ),
        )
        .where(
            Deadline.id == notification.deadline_id,
            Deadline.user_id == notification.user_id,
            Opportunity.id == notification.opportunity_id,
            Opportunity.user_id == notification.user_id,
        )
    ).first()
    if row is None:
        return "deadline_missing"
    deadline = row[0]
    opportunity = row[1]
    user = row[2]
    rule = row[3]
    if deadline.utc_instant is None:
        return "deadline_incomplete"
    current_value = deadline_value(
        kind=deadline.kind,
        local_year=deadline.local_year,
        local_month=deadline.local_month,
        local_day=deadline.local_day,
        local_time=deadline.local_time,
        time_zone=deadline.time_zone,
        utc_instant=deadline.utc_instant,
    )
    if current_value != notification.deadline_value:
        return "deadline_changed"
    reason = eligibility_reason(
        _eligibility_input(
            deadline=deadline,
            opportunity=opportunity,
            user=user,
            rule=rule,
            channel=notification.channel,
            now=current,
        )
    )
    if reason is not None:
        return reason
    if not is_daytime_in_zone(current, user.time_zone or ""):
        return "outside_daytime"
    return None
