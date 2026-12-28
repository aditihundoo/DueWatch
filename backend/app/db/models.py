"""SQLAlchemy 2 models for the DueWatch schema.

Ownership is enforced in Postgres with composite foreign keys: child rows carry
`user_id` and reference their parent through `(parent_id, user_id)` rather than
`parent_id` alone. This prevents a row owned by one user from pointing at
another user's parent.
"""

from datetime import datetime, time
from typing import Any
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    Time,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

OPPORTUNITY_STATUSES = (
    "interested",
    "preparing",
    "submitted",
    "result_awaited",
    "accepted",
    "rejected",
    "closed",
)
DEADLINE_KINDS = ("opens", "early", "final", "documents", "result")
DEADLINE_STATES = ("suggested", "confirmed")
CHANGE_CLASSIFICATIONS = (
    "deadline_changed",
    "requirement_changed",
    "status_changed",
    "content_minor",
)
CHANGE_STATUSES = ("unreviewed", "accepted", "dismissed")
NOTIFICATION_CHANNELS = ("email", "web_push")
NOTIFICATION_STATUSES = ("pending", "sending", "sent", "failed", "skipped")
JOB_STATUSES = ("queued", "running", "succeeded", "failed", "dead")
SCHEDULER_RUN_STATUSES = ("running", "succeeded", "failed")


def _sql_in(column: str, values: tuple[str, ...]) -> str:
    quoted = ", ".join(f"'{value}'" for value in values)
    return f"{column} IN ({quoted})"


class User(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "users"

    google_sub: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    email: Mapped[str] = mapped_column(String(320), nullable=False, unique=True)
    display_name: Mapped[str | None] = mapped_column(String(255))
    avatar_url: Mapped[str | None] = mapped_column(Text)
    time_zone: Mapped[str | None] = mapped_column(String(64))
    calendar_token_hash: Mapped[str | None] = mapped_column(String(128), unique=True)
    email_reminders_enabled: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )

    __table_args__ = (
        CheckConstraint(
            "time_zone IS NULL OR length(btrim(time_zone)) > 0",
            name="time_zone_nonempty",
        ),
    )


class Session(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "sessions"

    user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    token_hash: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    csrf_token_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (Index("ix_sessions_user_id_expires_at", "user_id", "expires_at"),)


class RateLimit(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "rate_limits"

    bucket_key: Mapped[str] = mapped_column(String(255), nullable=False)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    window_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "bucket_key",
            "window_start",
            "window_seconds",
            name="uq_rate_limits_bucket_window",
        ),
        CheckConstraint("window_seconds > 0", name="window_positive"),
        CheckConstraint("count >= 0", name="count_nonnegative"),
        Index("ix_rate_limits_expires_at", "expires_at"),
    )


class Opportunity(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "opportunities"

    user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    organisation: Mapped[str | None] = mapped_column(String(300))
    type: Mapped[str | None] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        server_default=text("'interested'"),
    )
    tags: Mapped[list[str]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default=text("'[]'::jsonb"),
    )
    notes: Mapped[str | None] = mapped_column(Text)
    source_url: Mapped[str | None] = mapped_column(Text)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("id", "user_id", name="uq_opportunities_id_user"),
        CheckConstraint(_sql_in("status", OPPORTUNITY_STATUSES), name="status_valid"),
        CheckConstraint("jsonb_typeof(tags) = 'array'", name="tags_array"),
        Index("ix_opportunities_user_archived", "user_id", "archived_at"),
        Index("ix_opportunities_user_status", "user_id", "status"),
    )


class Deadline(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "deadlines"

    user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    opportunity_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    local_year: Mapped[int | None] = mapped_column(SmallInteger)
    local_month: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    local_day: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    local_time: Mapped[time | None] = mapped_column(Time)
    time_zone: Mapped[str | None] = mapped_column(String(64))
    utc_instant: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    state: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        server_default=text("'suggested'"),
    )
    source_snippet: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        ForeignKeyConstraint(
            ["opportunity_id", "user_id"],
            ["opportunities.id", "opportunities.user_id"],
            ondelete="CASCADE",
            name="fk_deadlines_opportunity_user",
        ),
        UniqueConstraint("id", "user_id", name="uq_deadlines_id_user"),
        UniqueConstraint(
            "id",
            "opportunity_id",
            "user_id",
            name="uq_deadlines_id_opportunity_user",
        ),
        CheckConstraint(_sql_in("kind", DEADLINE_KINDS), name="kind_valid"),
        CheckConstraint(_sql_in("state", DEADLINE_STATES), name="state_valid"),
        CheckConstraint(
            "local_year IS NULL OR local_year BETWEEN 1 AND 9999",
            name="year_range",
        ),
        CheckConstraint("local_month BETWEEN 1 AND 12", name="month_range"),
        CheckConstraint("local_day BETWEEN 1 AND 31", name="day_range"),
        CheckConstraint(
            "(local_month IN (4, 6, 9, 11) AND local_day <= 30) "
            "OR (local_month = 2 AND ("
            "local_day <= 28 OR (local_day = 29 AND (local_year IS NULL OR ("
            "local_year % 4 = 0 AND (local_year % 100 <> 0 OR local_year % 400 = 0)"
            "))))"
            ") OR (local_month IN (1, 3, 5, 7, 8, 10, 12) AND local_day <= 31)",
            name="valid_calendar_date",
        ),
        CheckConstraint(
            "time_zone IS NULL OR length(btrim(time_zone)) > 0",
            name="time_zone_nonempty",
        ),
        CheckConstraint(
            "utc_instant IS NULL OR (local_year IS NOT NULL AND time_zone IS NOT NULL)",
            name="utc_requires_known_date_zone",
        ),
        CheckConstraint(
            "state <> 'confirmed' OR ("
            "local_year IS NOT NULL AND local_month IS NOT NULL AND local_day IS NOT NULL "
            "AND time_zone IS NOT NULL AND utc_instant IS NOT NULL)",
            name="confirmed_complete",
        ),
        Index("ix_deadlines_user_utc_instant", "user_id", "utc_instant"),
        Index("ix_deadlines_opportunity_id", "opportunity_id"),
    )


class Document(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "documents"

    user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    opportunity_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    deadline_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True))
    name: Mapped[str] = mapped_column(String(300), nullable=False)
    required: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    is_complete: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))

    __table_args__ = (
        ForeignKeyConstraint(
            ["opportunity_id", "user_id"],
            ["opportunities.id", "opportunities.user_id"],
            ondelete="CASCADE",
            name="fk_documents_opportunity_user",
        ),
        ForeignKeyConstraint(
            ["deadline_id", "opportunity_id", "user_id"],
            ["deadlines.id", "deadlines.opportunity_id", "deadlines.user_id"],
            name="fk_documents_deadline_user",
            ondelete="SET NULL (deadline_id)",
        ),
        Index("ix_documents_opportunity_id", "opportunity_id"),
        Index("ix_documents_deadline_id", "deadline_id"),
    )


class Page(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "pages"

    user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    opportunity_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    is_paused: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    etag: Mapped[str | None] = mapped_column(String(512))
    last_modified: Mapped[str | None] = mapped_column(String(256))
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_check_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    consecutive_failures: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    last_error_code: Mapped[str | None] = mapped_column(String(100))

    __table_args__ = (
        ForeignKeyConstraint(
            ["opportunity_id", "user_id"],
            ["opportunities.id", "opportunities.user_id"],
            ondelete="CASCADE",
            name="fk_pages_opportunity_user",
        ),
        UniqueConstraint("id", "user_id", name="uq_pages_id_user"),
        CheckConstraint("length(btrim(url)) > 0", name="url_nonempty"),
        CheckConstraint("consecutive_failures >= 0", name="failures_nonnegative"),
        Index("ix_pages_user_opportunity", "user_id", "opportunity_id"),
        Index("ix_pages_next_check_at", "next_check_at"),
    )


class Snapshot(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "snapshots"

    user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    page_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    normalised_text: Mapped[str] = mapped_column(Text, nullable=False)
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["page_id", "user_id"],
            ["pages.id", "pages.user_id"],
            ondelete="CASCADE",
            name="fk_snapshots_page_user",
        ),
        Index("ix_snapshots_page_fetched_at", "page_id", "fetched_at"),
    )


class Change(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "changes"

    user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    opportunity_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    page_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True))
    deadline_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True))
    classification: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        server_default=text("'unreviewed'"),
    )
    old_value: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    new_value: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    evidence: Mapped[str | None] = mapped_column(Text)
    diff_snippet: Mapped[str | None] = mapped_column(Text)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        ForeignKeyConstraint(
            ["opportunity_id", "user_id"],
            ["opportunities.id", "opportunities.user_id"],
            ondelete="CASCADE",
            name="fk_changes_opportunity_user",
        ),
        ForeignKeyConstraint(
            ["page_id", "user_id"],
            ["pages.id", "pages.user_id"],
            name="fk_changes_page_user",
            ondelete="SET NULL (page_id)",
        ),
        ForeignKeyConstraint(
            ["deadline_id", "opportunity_id", "user_id"],
            ["deadlines.id", "deadlines.opportunity_id", "deadlines.user_id"],
            name="fk_changes_deadline_user",
            ondelete="SET NULL (deadline_id)",
        ),
        CheckConstraint(
            _sql_in("classification", CHANGE_CLASSIFICATIONS),
            name="classification_valid",
        ),
        CheckConstraint(_sql_in("status", CHANGE_STATUSES), name="status_valid"),
        Index("ix_changes_user_status", "user_id", "status"),
        Index("ix_changes_opportunity_created_at", "opportunity_id", "created_at"),
        Index("ix_changes_page_id", "page_id"),
    )


class ReminderRule(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "reminder_rules"

    user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    opportunity_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    offsets_days: Mapped[list[int]] = mapped_column(
        JSONB,
        nullable=False,
        default=lambda: [30, 14, 7, 3, 1],
        server_default=text("'[30,14,7,3,1]'::jsonb"),
    )
    channels: Mapped[list[str]] = mapped_column(
        JSONB,
        nullable=False,
        default=lambda: ["email", "web_push"],
        server_default=text('\'["email","web_push"]\'::jsonb'),
    )
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))

    __table_args__ = (
        ForeignKeyConstraint(
            ["opportunity_id", "user_id"],
            ["opportunities.id", "opportunities.user_id"],
            ondelete="CASCADE",
            name="fk_reminder_rules_opportunity_user",
        ),
        UniqueConstraint(
            "opportunity_id",
            "user_id",
            name="uq_reminder_rules_opportunity_user",
        ),
        CheckConstraint("jsonb_typeof(offsets_days) = 'array'", name="offsets_array"),
        CheckConstraint("jsonb_typeof(channels) = 'array'", name="channels_array"),
    )


class Notification(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "notifications"

    user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    opportunity_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    deadline_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    deadline_value: Mapped[str] = mapped_column(String(100), nullable=False)
    offset_days: Mapped[int] = mapped_column(Integer, nullable=False)
    channel: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        server_default=text("'pending'"),
    )
    scheduled_for: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_code: Mapped[str | None] = mapped_column(String(100))
    attempt_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    attempt_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        ForeignKeyConstraint(
            ["opportunity_id", "user_id"],
            ["opportunities.id", "opportunities.user_id"],
            ondelete="CASCADE",
            name="fk_notifications_opportunity_user",
        ),
        ForeignKeyConstraint(
            ["deadline_id", "opportunity_id", "user_id"],
            ["deadlines.id", "deadlines.opportunity_id", "deadlines.user_id"],
            name="fk_notifications_deadline_user",
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "user_id",
            "deadline_id",
            "deadline_value",
            "offset_days",
            "channel",
            name="uq_notifications_idempotency",
        ),
        CheckConstraint("offset_days >= 0", name="offset_nonnegative"),
        CheckConstraint("attempt_count >= 0", name="attempt_count_nonnegative"),
        CheckConstraint(_sql_in("channel", NOTIFICATION_CHANNELS), name="channel_valid"),
        CheckConstraint(_sql_in("status", NOTIFICATION_STATUSES), name="status_valid"),
        Index("ix_notifications_user_status", "user_id", "status"),
        Index("ix_notifications_deadline_id", "deadline_id"),
        Index(
            "ix_notifications_email_dispatch",
            "channel",
            "status",
            "scheduled_for",
        ),
    )


class PushSubscription(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "push_subscriptions"

    user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    endpoint: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    p256dh: Mapped[str] = mapped_column(String(255), nullable=False)
    auth: Mapped[str] = mapped_column(String(255), nullable=False)
    user_agent_label: Mapped[str | None] = mapped_column(String(300))
    failure_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    disabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("failure_count >= 0", name="failure_count_nonnegative"),
        Index("ix_push_subscriptions_user_id", "user_id"),
    )


class Job(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "jobs"

    user_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
    )
    opportunity_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True))
    type: Mapped[str] = mapped_column(String(50), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(255), unique=True)
    status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        server_default=text("'queued'"),
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("5"))
    run_after: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    locked_by: Mapped[str | None] = mapped_column(String(100))
    last_error: Mapped[str | None] = mapped_column(Text)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        ForeignKeyConstraint(
            ["opportunity_id", "user_id"],
            ["opportunities.id", "opportunities.user_id"],
            ondelete="CASCADE",
            name="fk_jobs_opportunity_user",
        ),
        CheckConstraint("jsonb_typeof(payload) = 'object'", name="payload_object"),
        CheckConstraint(
            "opportunity_id IS NULL OR user_id IS NOT NULL",
            name="opportunity_requires_user",
        ),
        CheckConstraint(_sql_in("status", JOB_STATUSES), name="status_valid"),
        CheckConstraint("attempts >= 0", name="attempts_nonnegative"),
        CheckConstraint("max_attempts > 0", name="max_attempts_positive"),
        Index("ix_jobs_status_run_after", "status", "run_after"),
        Index("ix_jobs_locked_at", "locked_at"),
        Index("ix_jobs_type_status", "type", "status"),
    )


class SchedulerRun(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "scheduler_runs"

    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        server_default=text("'running'"),
    )
    claimed: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    succeeded: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    failed: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    deferred: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    remaining: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    error_code: Mapped[str | None] = mapped_column(String(100))

    __table_args__ = (
        CheckConstraint(
            _sql_in("status", SCHEDULER_RUN_STATUSES),
            name="status_valid",
        ),
        CheckConstraint("duration_ms IS NULL OR duration_ms >= 0", name="duration_nonnegative"),
        CheckConstraint("claimed >= 0", name="claimed_nonnegative"),
        CheckConstraint("succeeded >= 0", name="succeeded_nonnegative"),
        CheckConstraint("failed >= 0", name="failed_nonnegative"),
        CheckConstraint("deferred >= 0", name="deferred_nonnegative"),
        CheckConstraint("remaining >= 0", name="remaining_nonnegative"),
        Index("ix_scheduler_runs_started_at", "started_at"),
        Index("ix_scheduler_runs_status_finished_at", "status", "finished_at"),
    )
