"""Initial domain schema: all 14 DueWatch tables.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-24
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0001_initial_schema"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "rate_limits",
        sa.Column("bucket_key", sa.String(length=255), nullable=False),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("window_seconds", sa.Integer(), nullable=False),
        sa.Column("count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.UniqueConstraint(
            "bucket_key",
            "window_start",
            "window_seconds",
            name=op.f("uq_rate_limits_bucket_window"),
        ),
        sa.CheckConstraint("count >= 0", name=op.f("ck_rate_limits_count_nonnegative")),
        sa.CheckConstraint("window_seconds > 0", name=op.f("ck_rate_limits_window_positive")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_rate_limits")),
    )
    op.create_table(
        "scheduler_runs",
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column(
            "status", sa.String(length=16), server_default=sa.text("'running'"), nullable=False
        ),
        sa.Column("claimed", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("succeeded", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("failed", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("deferred", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("remaining", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("error_code", sa.String(length=100), nullable=True),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("failed >= 0", name=op.f("ck_scheduler_runs_failed_nonnegative")),
        sa.CheckConstraint(
            "duration_ms IS NULL OR duration_ms >= 0",
            name=op.f("ck_scheduler_runs_duration_nonnegative"),
        ),
        sa.CheckConstraint("deferred >= 0", name=op.f("ck_scheduler_runs_deferred_nonnegative")),
        sa.CheckConstraint("claimed >= 0", name=op.f("ck_scheduler_runs_claimed_nonnegative")),
        sa.CheckConstraint(
            "status IN ('running', 'succeeded', 'failed')",
            name=op.f("ck_scheduler_runs_status_valid"),
        ),
        sa.CheckConstraint("remaining >= 0", name=op.f("ck_scheduler_runs_remaining_nonnegative")),
        sa.CheckConstraint("succeeded >= 0", name=op.f("ck_scheduler_runs_succeeded_nonnegative")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_scheduler_runs")),
    )
    op.create_table(
        "users",
        sa.Column("google_sub", sa.String(length=255), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("display_name", sa.String(length=255), nullable=True),
        sa.Column("avatar_url", sa.Text(), nullable=True),
        sa.Column("time_zone", sa.String(length=64), nullable=True),
        sa.Column("calendar_token_hash", sa.String(length=128), nullable=True),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.CheckConstraint(
            "time_zone IS NULL OR length(btrim(time_zone)) > 0",
            name=op.f("ck_users_time_zone_nonempty"),
        ),
        sa.UniqueConstraint("calendar_token_hash", name=op.f("uq_users_calendar_token_hash")),
        sa.UniqueConstraint("email", name=op.f("uq_users_email")),
        sa.UniqueConstraint("google_sub", name=op.f("uq_users_google_sub")),
    )
    op.create_table(
        "opportunities",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("organisation", sa.String(length=300), nullable=True),
        sa.Column("type", sa.String(length=100), nullable=True),
        sa.Column(
            "status", sa.String(length=32), server_default=sa.text("'interested'"), nullable=False
        ),
        sa.Column(
            "tags",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("source_url", sa.Text(), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_opportunities_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_opportunities")),
        sa.CheckConstraint(
            "jsonb_typeof(tags) = 'array'", name=op.f("ck_opportunities_tags_array")
        ),
        sa.UniqueConstraint("id", "user_id", name=op.f("uq_opportunities_id_user")),
        sa.CheckConstraint(
            "status IN ('interested', 'preparing', 'submitted', 'result_awaited', "
            "'accepted', 'rejected', 'closed')",
            name=op.f("ck_opportunities_status_valid"),
        ),
    )
    op.create_table(
        "push_subscriptions",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("endpoint", sa.Text(), nullable=False),
        sa.Column("p256dh", sa.String(length=255), nullable=False),
        sa.Column("auth", sa.String(length=255), nullable=False),
        sa.Column("user_agent_label", sa.String(length=300), nullable=True),
        sa.Column("failure_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("disabled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_push_subscriptions")),
        sa.CheckConstraint(
            "failure_count >= 0", name=op.f("ck_push_subscriptions_failure_count_nonnegative")
        ),
        sa.UniqueConstraint("endpoint", name=op.f("uq_push_subscriptions_endpoint")),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_push_subscriptions_user_id_users"),
            ondelete="CASCADE",
        ),
    )
    op.create_table(
        "sessions",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.String(length=128), nullable=False),
        sa.Column("csrf_token_hash", sa.String(length=128), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.UniqueConstraint("token_hash", name=op.f("uq_sessions_token_hash")),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_sessions_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sessions")),
    )
    op.create_table(
        "deadlines",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("opportunity_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("local_year", sa.SmallInteger(), nullable=True),
        sa.Column("local_month", sa.SmallInteger(), nullable=False),
        sa.Column("local_day", sa.SmallInteger(), nullable=False),
        sa.Column("local_time", sa.Time(timezone=False), nullable=True),
        sa.Column("time_zone", sa.String(length=64), nullable=True),
        sa.Column("utc_instant", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "state", sa.String(length=16), server_default=sa.text("'suggested'"), nullable=False
        ),
        sa.Column("source_snippet", sa.Text(), nullable=True),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "state IN ('suggested', 'confirmed')", name=op.f("ck_deadlines_state_valid")
        ),
        sa.CheckConstraint(
            "state <> 'confirmed' OR (local_year IS NOT NULL AND "
            "local_month IS NOT NULL AND local_day IS NOT NULL AND "
            "time_zone IS NOT NULL AND utc_instant IS NOT NULL)",
            name=op.f("ck_deadlines_confirmed_complete"),
        ),
        sa.CheckConstraint(
            "(local_month IN (4, 6, 9, 11) AND local_day <= 30) OR "
            "(local_month = 2 AND (local_day <= 28 OR (local_day = 29 AND "
            "(local_year IS NULL OR (local_year % 4 = 0 AND "
            "(local_year % 100 <> 0 OR local_year % 400 = 0)))))) OR "
            "(local_month IN (1, 3, 5, 7, 8, 10, 12) AND local_day <= 31)",
            name=op.f("ck_deadlines_valid_calendar_date"),
        ),
        sa.CheckConstraint(
            "local_year IS NULL OR local_year BETWEEN 1 AND 9999",
            name=op.f("ck_deadlines_year_range"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_deadlines_user_id_users"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["opportunity_id", "user_id"],
            ["opportunities.id", "opportunities.user_id"],
            name=op.f("fk_deadlines_opportunity_user"),
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint(
            "id", "opportunity_id", "user_id", name=op.f("uq_deadlines_id_opportunity_user")
        ),
        sa.CheckConstraint(
            "time_zone IS NULL OR length(btrim(time_zone)) > 0",
            name=op.f("ck_deadlines_time_zone_nonempty"),
        ),
        sa.CheckConstraint("local_month BETWEEN 1 AND 12", name=op.f("ck_deadlines_month_range")),
        sa.CheckConstraint(
            "kind IN ('opens', 'early', 'final', 'documents', 'result')",
            name=op.f("ck_deadlines_kind_valid"),
        ),
        sa.CheckConstraint(
            "utc_instant IS NULL OR (local_year IS NOT NULL AND time_zone IS NOT NULL)",
            name=op.f("ck_deadlines_utc_requires_known_date_zone"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_deadlines")),
        sa.CheckConstraint("local_day BETWEEN 1 AND 31", name=op.f("ck_deadlines_day_range")),
        sa.UniqueConstraint("id", "user_id", name=op.f("uq_deadlines_id_user")),
    )
    op.create_table(
        "jobs",
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("opportunity_id", sa.Uuid(), nullable=True),
        sa.Column("type", sa.String(length=50), nullable=False),
        sa.Column(
            "payload",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("idempotency_key", sa.String(length=255), nullable=True),
        sa.Column(
            "status", sa.String(length=16), server_default=sa.text("'queued'"), nullable=False
        ),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("max_attempts", sa.Integer(), server_default=sa.text("5"), nullable=False),
        sa.Column(
            "run_after", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("locked_by", sa.String(length=100), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_jobs_user_id_users"), ondelete="CASCADE"
        ),
        sa.CheckConstraint("attempts >= 0", name=op.f("ck_jobs_attempts_nonnegative")),
        sa.UniqueConstraint("idempotency_key", name=op.f("uq_jobs_idempotency_key")),
        sa.ForeignKeyConstraint(
            ["opportunity_id", "user_id"],
            ["opportunities.id", "opportunities.user_id"],
            name=op.f("fk_jobs_opportunity_user"),
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("max_attempts > 0", name=op.f("ck_jobs_max_attempts_positive")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_jobs")),
        sa.CheckConstraint("jsonb_typeof(payload) = 'object'", name=op.f("ck_jobs_payload_object")),
        sa.CheckConstraint(
            "opportunity_id IS NULL OR user_id IS NOT NULL",
            name=op.f("ck_jobs_opportunity_requires_user"),
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed', 'dead')",
            name=op.f("ck_jobs_status_valid"),
        ),
    )
    op.create_table(
        "pages",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("opportunity_id", sa.Uuid(), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("is_paused", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("etag", sa.String(length=512), nullable=True),
        sa.Column("last_modified", sa.String(length=256), nullable=True),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("next_check_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "consecutive_failures", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column("last_error_code", sa.String(length=100), nullable=True),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["opportunity_id", "user_id"],
            ["opportunities.id", "opportunities.user_id"],
            name=op.f("fk_pages_opportunity_user"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_pages")),
        sa.UniqueConstraint("id", "user_id", name=op.f("uq_pages_id_user")),
        sa.CheckConstraint("consecutive_failures >= 0", name=op.f("ck_pages_failures_nonnegative")),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_pages_user_id_users"), ondelete="CASCADE"
        ),
        sa.CheckConstraint("length(btrim(url)) > 0", name=op.f("ck_pages_url_nonempty")),
    )
    op.create_table(
        "reminder_rules",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("opportunity_id", sa.Uuid(), nullable=False),
        sa.Column(
            "offsets_days",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[30,14,7,3,1]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "channels",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text('\'["email","web_push"]\'::jsonb'),
            nullable=False,
        ),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_reminder_rules_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["opportunity_id", "user_id"],
            ["opportunities.id", "opportunities.user_id"],
            name=op.f("fk_reminder_rules_opportunity_user"),
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(offsets_days) = 'array'", name=op.f("ck_reminder_rules_offsets_array")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_reminder_rules")),
        sa.UniqueConstraint(
            "opportunity_id", "user_id", name=op.f("uq_reminder_rules_opportunity_user")
        ),
        sa.CheckConstraint(
            "jsonb_typeof(channels) = 'array'", name=op.f("ck_reminder_rules_channels_array")
        ),
    )
    op.create_table(
        "changes",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("opportunity_id", sa.Uuid(), nullable=False),
        sa.Column("page_id", sa.Uuid(), nullable=True),
        sa.Column("deadline_id", sa.Uuid(), nullable=True),
        sa.Column("classification", sa.String(length=32), nullable=False),
        sa.Column(
            "status", sa.String(length=16), server_default=sa.text("'unreviewed'"), nullable=False
        ),
        sa.Column("old_value", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("new_value", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("evidence", sa.Text(), nullable=True),
        sa.Column("diff_snippet", sa.Text(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "classification IN ('deadline_changed', 'requirement_changed', "
            "'status_changed', 'content_minor')",
            name=op.f("ck_changes_classification_valid"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_changes")),
        sa.ForeignKeyConstraint(
            ["deadline_id", "opportunity_id", "user_id"],
            ["deadlines.id", "deadlines.opportunity_id", "deadlines.user_id"],
            name=op.f("fk_changes_deadline_user"),
            ondelete="SET NULL (deadline_id)",
        ),
        sa.ForeignKeyConstraint(
            ["opportunity_id", "user_id"],
            ["opportunities.id", "opportunities.user_id"],
            name=op.f("fk_changes_opportunity_user"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_changes_user_id_users"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["page_id", "user_id"],
            ["pages.id", "pages.user_id"],
            name=op.f("fk_changes_page_user"),
            ondelete="SET NULL (page_id)",
        ),
        sa.CheckConstraint(
            "status IN ('unreviewed', 'accepted', 'dismissed')",
            name=op.f("ck_changes_status_valid"),
        ),
    )
    op.create_table(
        "documents",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("opportunity_id", sa.Uuid(), nullable=False),
        sa.Column("deadline_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.String(length=300), nullable=False),
        sa.Column("required", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("is_complete", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("sort_order", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["deadline_id", "opportunity_id", "user_id"],
            ["deadlines.id", "deadlines.opportunity_id", "deadlines.user_id"],
            name=op.f("fk_documents_deadline_user"),
            ondelete="SET NULL (deadline_id)",
        ),
        sa.ForeignKeyConstraint(
            ["opportunity_id", "user_id"],
            ["opportunities.id", "opportunities.user_id"],
            name=op.f("fk_documents_opportunity_user"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_documents_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_documents")),
    )
    op.create_table(
        "notifications",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("opportunity_id", sa.Uuid(), nullable=False),
        sa.Column("deadline_id", sa.Uuid(), nullable=False),
        sa.Column("deadline_value", sa.String(length=100), nullable=False),
        sa.Column("offset_days", sa.Integer(), nullable=False),
        sa.Column("channel", sa.String(length=16), nullable=False),
        sa.Column(
            "status", sa.String(length=16), server_default=sa.text("'pending'"), nullable=False
        ),
        sa.Column("scheduled_for", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error_code", sa.String(length=100), nullable=True),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["deadline_id", "opportunity_id", "user_id"],
            ["deadlines.id", "deadlines.opportunity_id", "deadlines.user_id"],
            name=op.f("fk_notifications_deadline_user"),
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'sent', 'failed', 'skipped')",
            name=op.f("ck_notifications_status_valid"),
        ),
        sa.CheckConstraint("offset_days >= 0", name=op.f("ck_notifications_offset_nonnegative")),
        sa.CheckConstraint(
            "channel IN ('email', 'web_push')", name=op.f("ck_notifications_channel_valid")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_notifications")),
        sa.UniqueConstraint(
            "user_id",
            "deadline_id",
            "deadline_value",
            "offset_days",
            "channel",
            name=op.f("uq_notifications_idempotency"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_notifications_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["opportunity_id", "user_id"],
            ["opportunities.id", "opportunities.user_id"],
            name=op.f("fk_notifications_opportunity_user"),
            ondelete="CASCADE",
        ),
    )
    op.create_table(
        "snapshots",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("page_id", sa.Uuid(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("normalised_text", sa.Text(), nullable=False),
        sa.Column(
            "fetched_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["page_id", "user_id"],
            ["pages.id", "pages.user_id"],
            name=op.f("fk_snapshots_page_user"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_snapshots")),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_snapshots_user_id_users"), ondelete="CASCADE"
        ),
    )
    op.create_index(op.f("ix_rate_limits_expires_at"), "rate_limits", ["expires_at"], unique=False)
    op.create_index(
        op.f("ix_scheduler_runs_started_at"), "scheduler_runs", ["started_at"], unique=False
    )
    op.create_index(
        op.f("ix_scheduler_runs_status_finished_at"),
        "scheduler_runs",
        ["status", "finished_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_opportunities_user_archived"),
        "opportunities",
        ["user_id", "archived_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_opportunities_user_status"), "opportunities", ["user_id", "status"], unique=False
    )
    op.create_index(
        op.f("ix_push_subscriptions_user_id"), "push_subscriptions", ["user_id"], unique=False
    )
    op.create_index(
        op.f("ix_sessions_user_id_expires_at"), "sessions", ["user_id", "expires_at"], unique=False
    )
    op.create_index(
        op.f("ix_deadlines_opportunity_id"), "deadlines", ["opportunity_id"], unique=False
    )
    op.create_index(
        op.f("ix_deadlines_user_utc_instant"), "deadlines", ["user_id", "utc_instant"], unique=False
    )
    op.create_index(op.f("ix_jobs_locked_at"), "jobs", ["locked_at"], unique=False)
    op.create_index(op.f("ix_jobs_status_run_after"), "jobs", ["status", "run_after"], unique=False)
    op.create_index(op.f("ix_jobs_type_status"), "jobs", ["type", "status"], unique=False)
    op.create_index(op.f("ix_pages_next_check_at"), "pages", ["next_check_at"], unique=False)
    op.create_index(
        op.f("ix_pages_user_opportunity"), "pages", ["user_id", "opportunity_id"], unique=False
    )
    op.create_index(
        op.f("ix_changes_opportunity_created_at"),
        "changes",
        ["opportunity_id", "created_at"],
        unique=False,
    )
    op.create_index(op.f("ix_changes_page_id"), "changes", ["page_id"], unique=False)
    op.create_index(op.f("ix_changes_user_status"), "changes", ["user_id", "status"], unique=False)
    op.create_index(op.f("ix_documents_deadline_id"), "documents", ["deadline_id"], unique=False)
    op.create_index(
        op.f("ix_documents_opportunity_id"), "documents", ["opportunity_id"], unique=False
    )
    op.create_index(
        op.f("ix_notifications_deadline_id"), "notifications", ["deadline_id"], unique=False
    )
    op.create_index(
        op.f("ix_notifications_user_status"), "notifications", ["user_id", "status"], unique=False
    )
    op.create_index(
        op.f("ix_snapshots_page_fetched_at"), "snapshots", ["page_id", "fetched_at"], unique=False
    )

    # IANA zone validation cannot be expressed as a CHECK constraint because it
    # needs pg_timezone_names. Enforce it with a trigger on deadlines.
    op.execute("""
    CREATE OR REPLACE FUNCTION validate_deadline_time_zone() RETURNS trigger AS $$
    BEGIN
        IF NEW.time_zone IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM pg_timezone_names WHERE name = NEW.time_zone
        ) THEN
            RAISE EXCEPTION 'invalid IANA time zone: %', NEW.time_zone
                USING ERRCODE = '23514', CONSTRAINT = 'ck_deadlines_time_zone_iana';
        END IF;
        RETURN NEW;
    END;
    $$ LANGUAGE plpgsql
    """)
    op.execute("""
    CREATE TRIGGER trg_deadlines_time_zone_iana
        BEFORE INSERT OR UPDATE OF time_zone ON deadlines
        FOR EACH ROW EXECUTE FUNCTION validate_deadline_time_zone()
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_deadlines_time_zone_iana ON deadlines")
    op.execute("DROP FUNCTION IF EXISTS validate_deadline_time_zone()")
    op.drop_index(op.f("ix_snapshots_page_fetched_at"), table_name="snapshots")
    op.drop_index(op.f("ix_notifications_deadline_id"), table_name="notifications")
    op.drop_index(op.f("ix_notifications_user_status"), table_name="notifications")
    op.drop_index(op.f("ix_documents_deadline_id"), table_name="documents")
    op.drop_index(op.f("ix_documents_opportunity_id"), table_name="documents")
    op.drop_index(op.f("ix_changes_opportunity_created_at"), table_name="changes")
    op.drop_index(op.f("ix_changes_page_id"), table_name="changes")
    op.drop_index(op.f("ix_changes_user_status"), table_name="changes")
    op.drop_index(op.f("ix_pages_next_check_at"), table_name="pages")
    op.drop_index(op.f("ix_pages_user_opportunity"), table_name="pages")
    op.drop_index(op.f("ix_jobs_locked_at"), table_name="jobs")
    op.drop_index(op.f("ix_jobs_status_run_after"), table_name="jobs")
    op.drop_index(op.f("ix_jobs_type_status"), table_name="jobs")
    op.drop_index(op.f("ix_deadlines_opportunity_id"), table_name="deadlines")
    op.drop_index(op.f("ix_deadlines_user_utc_instant"), table_name="deadlines")
    op.drop_index(op.f("ix_sessions_user_id_expires_at"), table_name="sessions")
    op.drop_index(op.f("ix_push_subscriptions_user_id"), table_name="push_subscriptions")
    op.drop_index(op.f("ix_opportunities_user_archived"), table_name="opportunities")
    op.drop_index(op.f("ix_opportunities_user_status"), table_name="opportunities")
    op.drop_index(op.f("ix_scheduler_runs_started_at"), table_name="scheduler_runs")
    op.drop_index(op.f("ix_scheduler_runs_status_finished_at"), table_name="scheduler_runs")
    op.drop_index(op.f("ix_rate_limits_expires_at"), table_name="rate_limits")
    op.drop_table("snapshots")
    op.drop_table("notifications")
    op.drop_table("documents")
    op.drop_table("changes")
    op.drop_table("reminder_rules")
    op.drop_table("pages")
    op.drop_table("jobs")
    op.drop_table("deadlines")
    op.drop_table("sessions")
    op.drop_table("push_subscriptions")
    op.drop_table("opportunities")
    op.drop_table("users")
    op.drop_table("scheduler_runs")
    op.drop_table("rate_limits")
