"""Account email reminder switch and delivery attempt tracking.

Revision ID: 0002_email_reminders
Revises: 0001_initial_schema
Create Date: 2026-12-28
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0002_email_reminders"
down_revision: str | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column(
            "email_reminders_enabled",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
    )
    op.add_column(
        "notifications",
        sa.Column(
            "attempt_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
    )
    op.add_column(
        "notifications",
        sa.Column("attempt_started_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "notifications",
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.drop_constraint(op.f("ck_notifications_status_valid"), "notifications", type_="check")
    op.create_check_constraint(
        op.f("ck_notifications_status_valid"),
        "notifications",
        "status IN ('pending', 'sending', 'sent', 'failed', 'skipped')",
    )
    op.create_check_constraint(
        op.f("ck_notifications_attempt_count_nonnegative"),
        "notifications",
        "attempt_count >= 0",
    )
    op.create_index(
        op.f("ix_notifications_email_dispatch"),
        "notifications",
        ["channel", "status", "scheduled_for"],
        unique=False,
    )


def downgrade() -> None:
    op.execute(
        "UPDATE notifications SET status = 'failed', "
        "last_error_code = COALESCE(last_error_code, 'send_outcome_unknown') "
        "WHERE status = 'sending'"
    )
    op.drop_index(op.f("ix_notifications_email_dispatch"), table_name="notifications")
    op.drop_constraint(
        op.f("ck_notifications_attempt_count_nonnegative"), "notifications", type_="check"
    )
    op.drop_constraint(op.f("ck_notifications_status_valid"), "notifications", type_="check")
    op.create_check_constraint(
        op.f("ck_notifications_status_valid"),
        "notifications",
        "status IN ('pending', 'sent', 'failed', 'skipped')",
    )
    op.drop_column("notifications", "next_attempt_at")
    op.drop_column("notifications", "attempt_started_at")
    op.drop_column("notifications", "attempt_count")
    op.drop_column("users", "email_reminders_enabled")
