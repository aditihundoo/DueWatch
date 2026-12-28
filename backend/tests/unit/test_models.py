"""Unit tests for the SQLAlchemy schema and the initial migration."""

from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy import CheckConstraint, ForeignKeyConstraint, UniqueConstraint, Uuid

from alembic import command
from app.core.config import get_settings
from app.db import models  # noqa: F401
from app.db.base import Base

BACKEND_ROOT = Path(__file__).resolve().parents[2]

SPEC_TABLES = {
    "users",
    "sessions",
    "push_subscriptions",
    "opportunities",
    "deadlines",
    "documents",
    "pages",
    "snapshots",
    "changes",
    "reminder_rules",
    "notifications",
    "jobs",
    "scheduler_runs",
    "rate_limits",
}

COMPOSITE_OWNERSHIP_FKS = {
    "deadlines": {("opportunity_id", "user_id")},
    "documents": {
        ("opportunity_id", "user_id"),
        ("deadline_id", "opportunity_id", "user_id"),
    },
    "pages": {("opportunity_id", "user_id")},
    "snapshots": {("page_id", "user_id")},
    "changes": {
        ("opportunity_id", "user_id"),
        ("page_id", "user_id"),
        ("deadline_id", "opportunity_id", "user_id"),
    },
    "reminder_rules": {("opportunity_id", "user_id")},
    "notifications": {
        ("opportunity_id", "user_id"),
        ("deadline_id", "opportunity_id", "user_id"),
    },
    "jobs": {("opportunity_id", "user_id")},
}


def test_metadata_defines_exactly_the_14_spec_tables() -> None:
    assert set(Base.metadata.tables) == SPEC_TABLES
    assert len(Base.metadata.tables) == 14


def test_every_table_has_uuid_pk_and_utc_timestamps() -> None:
    for table in Base.metadata.tables.values():
        assert table.c.id.primary_key, table.name
        assert isinstance(table.c.id.type, Uuid), table.name
        assert getattr(table.c.created_at.type, "timezone", False) is True, table.name
        assert getattr(table.c.updated_at.type, "timezone", False) is True, table.name
        assert table.c.created_at.nullable is False, table.name
        assert table.c.updated_at.nullable is False, table.name


def test_deadline_checks_cover_confirmed_completeness_and_calendar_dates() -> None:
    table = Base.metadata.tables["deadlines"]
    checks = {
        constraint.name: str(constraint.sqltext)
        for constraint in table.constraints
        if isinstance(constraint, CheckConstraint)
    }

    confirmed = checks["ck_deadlines_confirmed_complete"]
    for column in ("local_year", "local_month", "local_day", "time_zone", "utc_instant"):
        assert f"{column} IS NOT NULL" in confirmed

    calendar = checks["ck_deadlines_valid_calendar_date"]
    assert "local_month = 2" in calendar
    assert "local_day = 29" in calendar
    assert "% 4 = 0" in calendar
    assert "% 100 <> 0" in calendar
    assert "% 400 = 0" in calendar
    assert "local_month IN (4, 6, 9, 11)" in calendar

    assert "utc_instant IS NULL OR" in checks["ck_deadlines_utc_requires_known_date_zone"]


def test_child_tables_enforce_ownership_with_composite_foreign_keys() -> None:
    for table_name, expected_local_columns in COMPOSITE_OWNERSHIP_FKS.items():
        table = Base.metadata.tables[table_name]
        actual = {
            tuple(element.parent.name for element in constraint.elements)
            for constraint in table.constraints
            if isinstance(constraint, ForeignKeyConstraint)
            and any(element.column.name == "user_id" for element in constraint.elements)
            and len(constraint.elements) > 1
        }
        assert expected_local_columns <= actual, table_name

    opportunities = Base.metadata.tables["opportunities"]
    assert "uq_opportunities_id_user" in {
        constraint.name
        for constraint in opportunities.constraints
        if isinstance(constraint, UniqueConstraint)
    }
    deadlines = Base.metadata.tables["deadlines"]
    assert "uq_deadlines_id_opportunity_user" in {
        constraint.name
        for constraint in deadlines.constraints
        if isinstance(constraint, UniqueConstraint)
    }
    pages = Base.metadata.tables["pages"]
    assert "uq_pages_id_user" in {
        constraint.name
        for constraint in pages.constraints
        if isinstance(constraint, UniqueConstraint)
    }


def test_notification_idempotency_key_covers_deadline_value_and_channel() -> None:
    table = Base.metadata.tables["notifications"]
    unique = {
        constraint.name: tuple(column.name for column in constraint.columns)
        for constraint in table.constraints
        if isinstance(constraint, UniqueConstraint)
    }
    assert unique["uq_notifications_idempotency"] == (
        "user_id",
        "deadline_id",
        "deadline_value",
        "offset_days",
        "channel",
    )


def test_email_settings_and_dispatch_attempt_fields_are_modeled() -> None:
    users = Base.metadata.tables["users"]
    assert users.c.email_reminders_enabled.nullable is False
    notifications = Base.metadata.tables["notifications"]
    for column in ("attempt_count", "attempt_started_at", "next_attempt_at"):
        assert column in notifications.c
    assert notifications.c.attempt_count.nullable is False
    status_checks = [
        str(constraint.sqltext)
        for constraint in notifications.constraints
        if isinstance(constraint, CheckConstraint)
        and constraint.name == "ck_notifications_status_valid"
    ]
    assert status_checks and "sending" in status_checks[0]
    attempt_checks = [
        str(constraint.sqltext)
        for constraint in notifications.constraints
        if isinstance(constraint, CheckConstraint)
        and constraint.name == "ck_notifications_attempt_count_nonnegative"
    ]
    assert attempt_checks
    assert "ix_notifications_email_dispatch" in {index.name for index in notifications.indexes}


def test_initial_migration_renders_offline_sql(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://user:pass@localhost:5432/duewatch")
    get_settings.cache_clear()

    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", (BACKEND_ROOT / "alembic").as_posix())

    output = StringIO()
    with redirect_stdout(output):
        command.upgrade(config, "head", sql=True)
    sql = output.getvalue()

    for table in SPEC_TABLES:
        assert f"CREATE TABLE {table} (" in sql
    assert sql.count("CREATE TABLE ") == len(SPEC_TABLES) + 1  # includes alembic_version
    assert "CONSTRAINT ck_deadlines_confirmed_complete" in sql
    assert "CONSTRAINT ck_deadlines_valid_calendar_date" in sql
    assert "ck_deadlines_ck_deadlines" not in sql
    assert "CONSTRAINT fk_deadlines_opportunity_user FOREIGN KEY(opportunity_id, user_id)" in sql
    assert "ON DELETE SET NULL (deadline_id)" in sql
    assert "CREATE TRIGGER trg_deadlines_time_zone_iana" in sql
    assert "email_reminders_enabled" in sql
    assert "attempt_count" in sql
    assert "attempt_started_at" in sql
    assert "next_attempt_at" in sql
    assert "ix_notifications_email_dispatch" in sql


def test_email_migration_renders_exact_constraint_names_offline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://user:pass@localhost:5432/duewatch")
    get_settings.cache_clear()

    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", (BACKEND_ROOT / "alembic").as_posix())

    upgrade_output = StringIO()
    with redirect_stdout(upgrade_output):
        command.upgrade(config, "0001_initial_schema:head", sql=True)
    upgrade_sql = upgrade_output.getvalue()

    downgrade_output = StringIO()
    with redirect_stdout(downgrade_output):
        command.downgrade(config, "head:0001_initial_schema", sql=True)
    downgrade_sql = downgrade_output.getvalue()

    for sql in (upgrade_sql, downgrade_sql):
        assert "ck_notifications_ck_notifications" not in sql

    assert "ALTER TABLE notifications DROP CONSTRAINT ck_notifications_status_valid;" in upgrade_sql
    assert (
        "ALTER TABLE notifications ADD CONSTRAINT ck_notifications_status_valid CHECK "
        "(status IN ('pending', 'sending', 'sent', 'failed', 'skipped'));" in upgrade_sql
    )
    assert (
        "ALTER TABLE notifications ADD CONSTRAINT "
        "ck_notifications_attempt_count_nonnegative CHECK (attempt_count >= 0);" in upgrade_sql
    )
    assert "CREATE INDEX ix_notifications_email_dispatch " in upgrade_sql

    assert "DROP INDEX ix_notifications_email_dispatch;" in downgrade_sql
    assert (
        "ALTER TABLE notifications DROP CONSTRAINT "
        "ck_notifications_attempt_count_nonnegative;" in downgrade_sql
    )
    assert (
        "ALTER TABLE notifications DROP CONSTRAINT ck_notifications_status_valid;" in downgrade_sql
    )
    assert (
        "ALTER TABLE notifications ADD CONSTRAINT ck_notifications_status_valid CHECK "
        "(status IN ('pending', 'sent', 'failed', 'skipped'));" in downgrade_sql
    )
