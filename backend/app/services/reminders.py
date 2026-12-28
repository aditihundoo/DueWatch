"""Reminder planning, bounded scans and crash-safe email dispatch.

Reminder scans materialize ``notifications`` rows for both channels, while
dispatch only ever claims and updates ``channel='email'`` rows. Every provider
attempt is recorded as ``sending`` before the HTTP call and finalized after.
Unknown outcomes (timeouts, crashes or stale claims) become terminal
``send_outcome_unknown`` failures and are never retried automatically.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any, cast
from uuid import UUID

from sqlalchemy import and_, delete, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session as ORMSession

from app.adapters.brevo import (
    BrevoError,
    BrevoOutcomeUnknownError,
    BrevoPermanentError,
    BrevoTemporaryError,
    EmailClient,
)
from app.core.config import Settings, get_settings
from app.db.models import Deadline, Job, Notification, Opportunity, ReminderRule, User
from app.domain.email import email_retry_delay_seconds, render_reminder_email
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
    next_daytime,
    plan_channel_reminders,
)
from app.services import email as email_service

if TYPE_CHECKING:
    from app.services.jobs import JobContext

logger = logging.getLogger(__name__)

REMINDER_SCAN_JOB_TYPE = "reminder_scan"
EMAIL_DISPATCH_JOB_TYPE = "email_dispatch"
REMINDER_SCAN_BATCH_SIZE = 100
EMAIL_DISPATCH_BATCH_SIZE = 100
SUPERSEDED_BY_CATCH_UP = "superseded_by_catch_up"
SEND_OUTCOME_UNKNOWN = "send_outcome_unknown"
DAILY_CAP_REACHED = "daily_cap_reached"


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


@dataclass(frozen=True)
class EmailDispatchResult:
    processed: int = 0
    attempted: int = 0
    sent: int = 0
    deferred: int = 0
    failed: int = 0
    skipped: int = 0
    superseded: int = 0
    stale_recovered: int = 0
    cap_reached: bool = False
    last_processed_id: UUID | None = None


@dataclass(frozen=True)
class LiveReminderContext:
    deadline: Deadline
    opportunity: Opportunity
    user: User
    rule: ReminderRule | None


def _user_email_reminders_enabled(user: User) -> bool:
    value = getattr(user, "email_reminders_enabled", True)
    return True if value is None else bool(value)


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
        email_reminders_enabled=_user_email_reminders_enabled(user),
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


def cancel_pending_email_notifications(db: ORMSession, *, user_id: UUID) -> int:
    """Cancel unsent email rows when the account-wide email switch is turned off.

    Never touches ``web_push`` rows. The caller owns the transaction.
    """
    statement = delete(Notification).where(
        Notification.user_id == user_id,
        Notification.channel == "email",
        Notification.status == "pending",
    )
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
        if base_reason == "email_disabled":
            # Only email is disabled; leave any pending web_push rows untouched.
            db.execute(
                delete(Notification).where(
                    Notification.user_id == deadline.user_id,
                    Notification.deadline_id == deadline.id,
                    Notification.channel == "email",
                    Notification.status == "pending",
                )
            )
        else:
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
    elif get_settings().email_sending_enabled:
        # Schedule dispatch only after the final scan page so every deadline
        # planned in this hour is visible to the first dispatch pass.
        enqueue_hourly_email_dispatch(db, now=now)


def _load_live_context(db: ORMSession, *, notification: Notification) -> LiveReminderContext | None:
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
        return None
    return LiveReminderContext(
        deadline=row[0],
        opportunity=row[1],
        user=row[2],
        rule=row[3],
    )


def _notification_eligibility_reason(
    *,
    notification: Notification,
    context: LiveReminderContext,
    now: datetime,
) -> str | None:
    deadline = context.deadline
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
            opportunity=context.opportunity,
            user=context.user,
            rule=context.rule,
            channel=notification.channel,
            now=now.astimezone(UTC),
        )
    )
    if reason is not None:
        return reason
    if not is_daytime_in_zone(now, context.user.time_zone or ""):
        return "outside_daytime"
    return None


def send_eligibility_reason(
    db: ORMSession, *, notification: Notification, now: datetime
) -> str | None:
    """Re-check live eligibility immediately before any provider dispatch."""
    if notification.status not in ("pending", "sending"):
        return "notification_not_pending"
    current = now.astimezone(UTC)
    if notification.scheduled_for is None or notification.scheduled_for.astimezone(UTC) > current:
        return "not_due"
    context = _load_live_context(db, notification=notification)
    if context is None:
        return "deadline_missing"
    return _notification_eligibility_reason(
        notification=notification,
        context=context,
        now=current,
    )


def _enqueue_email_dispatch_job(
    db: ORMSession,
    *,
    key: str,
    payload: dict[str, Any],
) -> None:
    statement = (
        pg_insert(Job)
        .values(
            type=EMAIL_DISPATCH_JOB_TYPE,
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


def enqueue_hourly_email_dispatch(
    db: ORMSession,
    *,
    now: datetime | None = None,
) -> str:
    """Idempotently enqueue this hour's email dispatch sweep."""
    current = (now or datetime.now(UTC)).astimezone(UTC)
    cycle = f"email_dispatch:{current.strftime('%Y%m%d%H')}"
    _enqueue_email_dispatch_job(db, key=cycle, payload={"cycle": cycle})
    return cycle


def _recover_stale_email_claims(
    db: ORMSession,
    *,
    now: datetime,
    lease_seconds: int,
) -> int:
    stale_before = now.astimezone(UTC) - timedelta(seconds=lease_seconds)
    rows = (
        db.execute(
            update(Notification)
            .where(
                Notification.channel == "email",
                Notification.status == "sending",
                or_(
                    Notification.attempt_started_at.is_(None),
                    Notification.attempt_started_at < stale_before,
                ),
            )
            .values(
                status="failed",
                last_error_code=SEND_OUTCOME_UNKNOWN,
                attempt_started_at=None,
                next_attempt_at=None,
                updated_at=now.astimezone(UTC),
            )
            .returning(Notification.id)
        )
        .scalars()
        .all()
    )
    return len(rows)


def _supersede_due_email_backlog(db: ORMSession, *, now: datetime) -> int:
    current = now.astimezone(UTC)
    rows: list[UUID] = list(
        db.execute(
            text(
                """
                UPDATE notifications
                SET status = 'skipped',
                    last_error_code = :reason,
                    next_attempt_at = NULL,
                    attempt_started_at = NULL,
                    updated_at = :now
                WHERE channel = 'email'
                  AND status = 'pending'
                  AND id IN (
                      SELECT id
                      FROM (
                          SELECT id,
                                 row_number() OVER (
                                     PARTITION BY user_id, deadline_id
                                     ORDER BY scheduled_for DESC NULLS LAST,
                                              offset_days ASC,
                                              id DESC
                                 ) AS rn
                          FROM notifications
                          WHERE channel = 'email'
                            AND status = 'pending'
                            AND scheduled_for IS NOT NULL
                            AND scheduled_for <= :now
                      ) ranked
                      WHERE rn > 1
                  )
                RETURNING id
                """
            ),
            {"reason": SUPERSEDED_BY_CATCH_UP, "now": current},
        )
        .scalars()
        .all()
    )
    return len(rows)


def _due_email_candidate_ids(
    db: ORMSession,
    *,
    now: datetime,
    limit: int,
) -> list[UUID]:
    current = now.astimezone(UTC)
    statement = (
        select(Notification.id)
        .where(
            Notification.channel == "email",
            Notification.status == "pending",
            Notification.scheduled_for.is_not(None),
            Notification.scheduled_for <= current,
            or_(
                Notification.next_attempt_at.is_(None),
                Notification.next_attempt_at <= current,
            ),
        )
        .order_by(Notification.scheduled_for.asc(), Notification.id.asc())
        .limit(limit)
    )
    return [row_id for row_id in db.scalars(statement).all()]


def _source_local_date(deadline: Deadline, fallback: date) -> date:
    if deadline.local_year is None:
        return fallback
    return date(deadline.local_year, deadline.local_month, deadline.local_day)


def dispatch_due_email_reminders(
    db: ORMSession,
    *,
    settings: Settings,
    client: EmailClient | None = None,
    now: datetime | None = None,
) -> EmailDispatchResult:
    """Claim, send and finalize a bounded batch of due email reminders.

    Only ``channel='email'`` rows are selected or updated, so ``web_push`` rows
    remain completely untouched. While ``EMAIL_SENDING_ENABLED`` is false no
    rows are changed and no provider client is called.
    """
    if not settings.email_sending_enabled:
        return EmailDispatchResult()

    current = (now or datetime.now(UTC)).astimezone(UTC)
    processed = attempted = sent = deferred = failed = skipped = 0
    last_processed_id: UUID | None = None

    try:
        stale_recovered = _recover_stale_email_claims(
            db,
            now=current,
            lease_seconds=settings.email_claim_lease_seconds,
        )
        superseded = _supersede_due_email_backlog(db, now=current)
        db.commit()
    except Exception:
        db.rollback()
        raise

    candidate_ids = _due_email_candidate_ids(db, now=current, limit=EMAIL_DISPATCH_BATCH_SIZE)
    db.rollback()
    if not candidate_ids:
        return EmailDispatchResult(
            superseded=superseded,
            stale_recovered=stale_recovered,
        )

    resolved_client = client or email_service.get_email_client(settings)
    cap_reached = False

    for notification_id in candidate_ids:
        try:
            notification = db.scalar(
                select(Notification)
                .where(
                    Notification.id == notification_id,
                    Notification.channel == "email",
                    Notification.status == "pending",
                )
                .with_for_update(skip_locked=True)
            )
            if notification is None:
                db.rollback()
                continue
            processed += 1
            last_processed_id = notification.id
            if (
                notification.scheduled_for is None
                or notification.scheduled_for.astimezone(UTC) > current
                or (
                    notification.next_attempt_at is not None
                    and notification.next_attempt_at.astimezone(UTC) > current
                )
            ):
                db.rollback()
                continue

            context = _load_live_context(db, notification=notification)
            reason: str | None
            if context is None:
                reason = "deadline_missing"
            else:
                reason = _notification_eligibility_reason(
                    notification=notification,
                    context=context,
                    now=current,
                )
            if reason is not None:
                if reason == "email_disabled":
                    db.delete(notification)
                    db.commit()
                    skipped += 1
                    continue
                if reason == "outside_daytime" and context is not None:
                    retry_at = next_daytime(current, context.user.time_zone or "")
                    notification.next_attempt_at = retry_at or (current + timedelta(hours=1))
                    notification.last_error_code = reason
                    notification.attempt_started_at = None
                    notification.updated_at = current
                    db.commit()
                    deferred += 1
                    continue
                notification.status = "skipped"
                notification.last_error_code = reason
                notification.attempt_started_at = None
                notification.next_attempt_at = None
                notification.updated_at = current
                db.commit()
                skipped += 1
                continue

            reserved = email_service.reserve_daily_email_quota(
                db,
                now=current,
                limit=settings.email_daily_limit,
            )
            if not reserved:
                notification.next_attempt_at = email_service.next_utc_day(current)
                notification.last_error_code = DAILY_CAP_REACHED
                notification.attempt_started_at = None
                notification.updated_at = current
                db.commit()
                cap_reached = True
                break

            assert context is not None
            deadline = context.deadline
            assert deadline.utc_instant is not None
            rendered = render_reminder_email(
                opportunity_title=context.opportunity.title,
                organisation=context.opportunity.organisation,
                kind=deadline.kind,
                deadline_utc=deadline.utc_instant,
                source_local_date=_source_local_date(deadline, current.date()),
                source_time_zone=deadline.time_zone,
                source_time=deadline.local_time,
                user_time_zone=context.user.time_zone or "",
                recipient_name=context.user.display_name,
                settings_url=email_service.settings_url_from_settings(settings),
                now=current,
            )
            attempt_number = int(notification.attempt_count or 0) + 1
            snapshot = (
                notification.id,
                context.user.email,
                context.user.display_name,
                rendered.subject,
                rendered.html_content,
                rendered.text_content,
            )
            notification.status = "sending"
            notification.attempt_count = attempt_number
            notification.attempt_started_at = current
            notification.next_attempt_at = None
            notification.last_error_code = None
            notification.updated_at = current
            db.commit()
        except Exception:
            db.rollback()
            raise

        attempted += 1
        notification_id, to_email, to_name, subject, html_content, text_content = snapshot
        try:
            resolved_client.send_email(
                to_email=to_email,
                to_name=to_name,
                subject=subject,
                html_content=html_content,
                text_content=text_content,
            )
        except BrevoTemporaryError as exc:
            delay = email_retry_delay_seconds(
                attempt_number,
                base_seconds=settings.email_retry_base_seconds,
                max_seconds=settings.email_retry_max_seconds,
                retry_after_seconds=exc.retry_after_seconds,
            )
            if attempt_number >= settings.email_max_attempts:
                values: dict[str, Any] = {
                    "status": "failed",
                    "last_error_code": exc.code,
                    "attempt_started_at": None,
                    "next_attempt_at": None,
                    "updated_at": current,
                }
                failed += 1
            else:
                values = {
                    "status": "pending",
                    "last_error_code": exc.code,
                    "attempt_started_at": None,
                    "next_attempt_at": current + timedelta(seconds=delay),
                    "updated_at": current,
                }
                deferred += 1
            try:
                db.execute(
                    update(Notification)
                    .where(
                        Notification.id == notification_id,
                        Notification.channel == "email",
                        Notification.status == "sending",
                    )
                    .values(**values)
                )
                db.commit()
            except Exception:
                db.rollback()
                raise
        except BrevoOutcomeUnknownError:
            try:
                db.execute(
                    update(Notification)
                    .where(
                        Notification.id == notification_id,
                        Notification.channel == "email",
                        Notification.status == "sending",
                    )
                    .values(
                        status="failed",
                        last_error_code=SEND_OUTCOME_UNKNOWN,
                        attempt_started_at=None,
                        next_attempt_at=None,
                        updated_at=current,
                    )
                )
                db.commit()
            except Exception:
                db.rollback()
                raise
            failed += 1
        except BrevoPermanentError as exc:
            try:
                db.execute(
                    update(Notification)
                    .where(
                        Notification.id == notification_id,
                        Notification.channel == "email",
                        Notification.status == "sending",
                    )
                    .values(
                        status="failed",
                        last_error_code=exc.code,
                        attempt_started_at=None,
                        next_attempt_at=None,
                        updated_at=current,
                    )
                )
                db.commit()
            except Exception:
                db.rollback()
                raise
            failed += 1
        except BrevoError:
            try:
                db.execute(
                    update(Notification)
                    .where(
                        Notification.id == notification_id,
                        Notification.channel == "email",
                        Notification.status == "sending",
                    )
                    .values(
                        status="failed",
                        last_error_code="provider_error",
                        attempt_started_at=None,
                        next_attempt_at=None,
                        updated_at=current,
                    )
                )
                db.commit()
            except Exception:
                db.rollback()
                raise
            failed += 1
        except Exception as exc:
            # Any unexpected outcome after a provider call is unknown: mark it
            # terminal so it can never be retried automatically.
            logger.warning(
                "email_dispatch_unknown_outcome notification_id=%s error_type=%s",
                notification_id,
                type(exc).__name__,
            )
            try:
                db.execute(
                    update(Notification)
                    .where(
                        Notification.id == notification_id,
                        Notification.channel == "email",
                        Notification.status == "sending",
                    )
                    .values(
                        status="failed",
                        last_error_code=SEND_OUTCOME_UNKNOWN,
                        attempt_started_at=None,
                        next_attempt_at=None,
                        updated_at=current,
                    )
                )
                db.commit()
            except Exception:
                db.rollback()
                raise
            failed += 1
        else:
            try:
                db.execute(
                    update(Notification)
                    .where(
                        Notification.id == notification_id,
                        Notification.channel == "email",
                        Notification.status == "sending",
                    )
                    .values(
                        status="sent",
                        sent_at=current,
                        last_error_code=None,
                        attempt_started_at=None,
                        next_attempt_at=None,
                        updated_at=current,
                    )
                )
                db.commit()
            except Exception:
                db.rollback()
                raise
            sent += 1

    return EmailDispatchResult(
        processed=processed,
        attempted=attempted,
        sent=sent,
        deferred=deferred,
        failed=failed,
        skipped=skipped,
        superseded=superseded,
        stale_recovered=stale_recovered,
        cap_reached=cap_reached,
        last_processed_id=last_processed_id,
    )


def handle_email_dispatch(db: ORMSession, context: JobContext) -> None:
    settings = get_settings()
    if not settings.email_sending_enabled:
        logger.info("email_dispatch skipped=disabled")
        return
    raw_cycle = context.payload.get("cycle")
    cycle = (
        raw_cycle
        if isinstance(raw_cycle, str) and raw_cycle
        else f"email_dispatch:{datetime.now(UTC).strftime('%Y%m%d%H')}"
    )
    result = dispatch_due_email_reminders(db, settings=settings)
    logger.info(
        "email_dispatch processed=%d attempted=%d sent=%d deferred=%d failed=%d "
        "skipped=%d superseded=%d stale_recovered=%d cap_reached=%s",
        result.processed,
        result.attempted,
        result.sent,
        result.deferred,
        result.failed,
        result.skipped,
        result.superseded,
        result.stale_recovered,
        result.cap_reached,
    )
    if (
        not result.cap_reached
        and result.last_processed_id is not None
        and result.processed >= EMAIL_DISPATCH_BATCH_SIZE
    ):
        remaining = _due_email_candidate_ids(db, now=datetime.now(UTC), limit=1)
        db.rollback()
        if remaining:
            _enqueue_email_dispatch_job(
                db,
                key=f"{cycle}:after:{result.last_processed_id}",
                payload={"cycle": cycle},
            )
