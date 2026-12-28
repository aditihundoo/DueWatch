"""Integration tests for migrations, constraints and ownership enforcement.

These tests create, downgrade and drop every table in the target database, so
they only ever run against an explicit disposable ``TEST_DATABASE_URL`` whose
database name contains ``test``. They never fall back to ``DATABASE_URL``.
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from alembic.config import Config
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

from alembic import command
from app.core.config import get_settings
from app.db.session import MIGRATION_ADVISORY_LOCK_KEY, _normalize_database_url

pytestmark = pytest.mark.integration

BACKEND_ROOT = Path(__file__).resolve().parents[2]

DOMAIN_TABLES = (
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
)

DEADLINE_INSERT = text(
    """
    INSERT INTO deadlines (
        user_id, opportunity_id, kind, local_year, local_month, local_day,
        local_time, time_zone, utc_instant, state, source_snippet
    ) VALUES (
        :user_id, :opportunity_id, :kind, :local_year, :local_month, :local_day,
        :local_time, :time_zone, :utc_instant, :state, :source_snippet
    )
    RETURNING id
    """
)


def _disposable_test_database_url() -> str:
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        if os.getenv("REQUIRE_POSTGRES") == "1":
            pytest.fail(
                "REQUIRE_POSTGRES=1 is set, but TEST_DATABASE_URL is not configured "
                "for destructive migration tests."
            )
        pytest.skip("TEST_DATABASE_URL not set; run with a disposable Postgres in Docker/CI.")

    database_name = (make_url(_normalize_database_url(url)).database or "").lower()
    if "test" not in database_name:
        pytest.fail(
            "Refusing destructive migration tests: TEST_DATABASE_URL must point to a "
            "disposable database whose name contains 'test'."
        )
    return url


def _alembic_config() -> Config:
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", (BACKEND_ROOT / "alembic").as_posix())
    return config


@pytest.fixture(scope="module")
def database_url() -> Iterator[str]:
    url = _disposable_test_database_url()
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("DATABASE_URL", url)
        get_settings.cache_clear()
        command.upgrade(_alembic_config(), "head")
        yield url
        get_settings.cache_clear()


@pytest.fixture(scope="module")
def engine(database_url: str) -> Iterator[Engine]:
    test_engine = create_engine(_normalize_database_url(database_url), pool_pre_ping=True)
    yield test_engine
    test_engine.dispose()


def _truncate_all(test_engine: Engine) -> None:
    table_list = ", ".join(DOMAIN_TABLES)
    with test_engine.begin() as connection:
        connection.execute(text(f"TRUNCATE TABLE {table_list} RESTART IDENTITY CASCADE"))


@pytest.fixture(autouse=True)
def _clean_database(engine: Engine) -> Iterator[None]:
    _truncate_all(engine)
    yield


def _create_user(test_engine: Engine, label: str) -> UUID:
    with test_engine.begin() as connection:
        user_id = connection.execute(
            text("INSERT INTO users (google_sub, email) VALUES (:sub, :email) RETURNING id"),
            {"sub": f"google-{label}", "email": f"{label}@example.test"},
        ).scalar_one()
    return user_id


def _create_opportunity(test_engine: Engine, user_id: UUID, title: str = "Programme") -> UUID:
    with test_engine.begin() as connection:
        opportunity_id = connection.execute(
            text(
                "INSERT INTO opportunities (user_id, title) VALUES (:user_id, :title) RETURNING id"
            ),
            {"user_id": user_id, "title": title},
        ).scalar_one()
    return opportunity_id


def _create_page(
    test_engine: Engine, user_id: UUID, opportunity_id: UUID, url: str = "https://example.test/a"
) -> UUID:
    with test_engine.begin() as connection:
        page_id = connection.execute(
            text(
                "INSERT INTO pages (user_id, opportunity_id, url) "
                "VALUES (:user_id, :opportunity_id, :url) RETURNING id"
            ),
            {"user_id": user_id, "opportunity_id": opportunity_id, "url": url},
        ).scalar_one()
    return page_id


def _deadline_values(user_id: UUID, opportunity_id: UUID, **overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "user_id": user_id,
        "opportunity_id": opportunity_id,
        "kind": "final",
        "local_year": 2031,
        "local_month": 12,
        "local_day": 28,
        "local_time": None,
        "time_zone": "Europe/London",
        "utc_instant": datetime(2031, 12, 28, 0, 0, tzinfo=UTC),
        "state": "confirmed",
        "source_snippet": None,
    }
    values.update(overrides)
    return values


def _create_deadline(
    test_engine: Engine, user_id: UUID, opportunity_id: UUID, **overrides: Any
) -> UUID:
    with test_engine.begin() as connection:
        deadline_id = connection.execute(
            DEADLINE_INSERT, _deadline_values(user_id, opportunity_id, **overrides)
        ).scalar_one()
    return deadline_id


def _assert_insert_rejected(
    test_engine: Engine, statement: Any, values: dict[str, Any], match: str
) -> None:
    with pytest.raises(IntegrityError, match=match), test_engine.begin() as connection:
        connection.execute(statement, values)


def test_upgrade_creates_all_tables_and_is_idempotent(engine: Engine) -> None:
    command.upgrade(_alembic_config(), "head")

    with engine.connect() as connection:
        tables = set(
            connection.execute(
                text("SELECT tablename FROM pg_tables WHERE schemaname = current_schema()")
            ).scalars()
        )
        version = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()

    assert set(DOMAIN_TABLES) <= tables
    assert version == "0002_email_reminders"
    with engine.connect() as connection:
        user_columns = set(
            connection.execute(
                text(
                    "SELECT column_name FROM information_schema.columns WHERE table_name = 'users'"
                )
            ).scalars()
        )
        notification_columns = set(
            connection.execute(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name = 'notifications'"
                )
            ).scalars()
        )
        dispatch_index = connection.execute(
            text(
                "SELECT indexname FROM pg_indexes "
                "WHERE tablename = 'notifications' "
                "AND indexname = 'ix_notifications_email_dispatch'"
            )
        ).scalar_one_or_none()
    assert "email_reminders_enabled" in user_columns
    assert {"attempt_count", "attempt_started_at", "next_attempt_at"} <= notification_columns
    assert dispatch_index == "ix_notifications_email_dispatch"


def test_downgrade_removes_domain_schema_and_upgrade_restores(engine: Engine) -> None:
    config = _alembic_config()
    try:
        command.downgrade(config, "base")
        with engine.connect() as connection:
            tables = set(
                connection.execute(
                    text("SELECT tablename FROM pg_tables WHERE schemaname = current_schema()")
                ).scalars()
            )
            function = connection.execute(
                text("SELECT to_regprocedure('validate_deadline_time_zone()')")
            ).scalar_one()
        assert tables.isdisjoint(DOMAIN_TABLES)
        assert function is None
    finally:
        command.upgrade(config, "head")

    with engine.connect() as connection:
        tables = set(
            connection.execute(
                text("SELECT tablename FROM pg_tables WHERE schemaname = current_schema()")
            ).scalars()
        )
    assert set(DOMAIN_TABLES) <= tables


@pytest.mark.parametrize(
    "overrides",
    [
        {"local_year": None, "utc_instant": None},
        {"time_zone": None, "utc_instant": None},
        {"utc_instant": None},
    ],
)
def test_confirmed_deadline_requires_year_month_day_zone_and_utc(
    engine: Engine, overrides: dict[str, Any]
) -> None:
    user_id = _create_user(engine, "confirmed-missing")
    opportunity_id = _create_opportunity(engine, user_id)

    _assert_insert_rejected(
        engine,
        DEADLINE_INSERT,
        _deadline_values(user_id, opportunity_id, **overrides),
        "ck_deadlines_confirmed_complete",
    )


def test_complete_confirmed_deadline_and_partial_suggested_deadline_are_accepted(
    engine: Engine,
) -> None:
    user_id = _create_user(engine, "accepted")
    opportunity_id = _create_opportunity(engine, user_id)

    confirmed_id = _create_deadline(engine, user_id, opportunity_id)
    suggested_id = _create_deadline(
        engine,
        user_id,
        opportunity_id,
        state="suggested",
        local_year=None,
        time_zone=None,
        utc_instant=None,
    )

    assert confirmed_id != suggested_id


@pytest.mark.parametrize(
    "overrides",
    [
        {"state": "suggested", "local_year": None},
        {"state": "suggested", "time_zone": None},
    ],
)
def test_utc_instant_requires_known_year_and_time_zone(
    engine: Engine, overrides: dict[str, Any]
) -> None:
    user_id = _create_user(engine, "utc-known")
    opportunity_id = _create_opportunity(engine, user_id)

    _assert_insert_rejected(
        engine,
        DEADLINE_INSERT,
        _deadline_values(user_id, opportunity_id, **overrides),
        "ck_deadlines_utc_requires_known_date_zone",
    )


@pytest.mark.parametrize(
    ("local_year", "local_month", "local_day"),
    [
        (2031, 2, 30),
        (2031, 4, 31),
        (2025, 2, 29),
        (2100, 2, 29),
        (2031, 6, 31),
    ],
)
def test_impossible_calendar_dates_are_rejected(
    engine: Engine, local_year: int, local_month: int, local_day: int
) -> None:
    user_id = _create_user(engine, "impossible-date")
    opportunity_id = _create_opportunity(engine, user_id)

    _assert_insert_rejected(
        engine,
        DEADLINE_INSERT,
        _deadline_values(
            user_id,
            opportunity_id,
            state="suggested",
            local_year=local_year,
            local_month=local_month,
            local_day=local_day,
            time_zone=None,
            utc_instant=None,
        ),
        "ck_deadlines_valid_calendar_date",
    )


@pytest.mark.parametrize(("local_month", "local_day"), [(13, 1), (0, 10), (1, 0), (1, 32)])
def test_out_of_range_month_or_day_is_rejected(
    engine: Engine, local_month: int, local_day: int
) -> None:
    user_id = _create_user(engine, "range-date")
    opportunity_id = _create_opportunity(engine, user_id)

    with pytest.raises(IntegrityError), engine.begin() as connection:
        connection.execute(
            DEADLINE_INSERT,
            _deadline_values(
                user_id,
                opportunity_id,
                state="suggested",
                local_year=2031,
                local_month=local_month,
                local_day=local_day,
                time_zone=None,
                utc_instant=None,
            ),
        )


@pytest.mark.parametrize(
    ("local_year", "local_month", "local_day"),
    [
        (2024, 2, 29),
        (2000, 2, 29),
        (None, 2, 29),
        (2031, 12, 31),
        (2031, 4, 30),
    ],
)
def test_valid_calendar_dates_are_accepted(
    engine: Engine, local_year: int | None, local_month: int, local_day: int
) -> None:
    user_id = _create_user(engine, "valid-date")
    opportunity_id = _create_opportunity(engine, user_id)

    deadline_id = _create_deadline(
        engine,
        user_id,
        opportunity_id,
        state="suggested",
        local_year=local_year,
        local_month=local_month,
        local_day=local_day,
        time_zone=None,
        utc_instant=None,
    )

    assert isinstance(deadline_id, UUID)


def test_invalid_iana_time_zone_is_rejected_and_valid_zones_are_accepted(
    engine: Engine,
) -> None:
    user_id = _create_user(engine, "time-zone")
    opportunity_id = _create_opportunity(engine, user_id)

    _assert_insert_rejected(
        engine,
        DEADLINE_INSERT,
        _deadline_values(
            user_id,
            opportunity_id,
            state="suggested",
            time_zone="Mars/Olympus",
            utc_instant=None,
        ),
        "invalid IANA time zone",
    )

    for zone in ("Europe/London", "America/Toronto", "Etc/GMT+12"):
        assert _create_deadline(
            engine,
            user_id,
            opportunity_id,
            state="suggested",
            time_zone=zone,
            utc_instant=None,
        )

    with (
        pytest.raises(IntegrityError, match="invalid IANA time zone"),
        engine.begin() as connection,
    ):
        connection.execute(
            text("UPDATE deadlines SET time_zone = :zone WHERE opportunity_id = :opp"),
            {"zone": "Not/AZone", "opp": opportunity_id},
        )


def test_cross_user_child_inserts_are_rejected(engine: Engine) -> None:
    user_a = _create_user(engine, "owner-a")
    user_b = _create_user(engine, "owner-b")
    opportunity_a = _create_opportunity(engine, user_a, "A programme")
    opportunity_b = _create_opportunity(engine, user_b, "B programme")
    deadline_a = _create_deadline(engine, user_a, opportunity_a)
    deadline_b = _create_deadline(engine, user_b, opportunity_b)
    page_a = _create_page(engine, user_a, opportunity_a, "https://example.test/a")
    page_b = _create_page(engine, user_b, opportunity_b, "https://example.test/b")

    cases: list[tuple[Any, dict[str, Any], str]] = [
        (
            DEADLINE_INSERT,
            _deadline_values(user_b, opportunity_a),
            "fk_deadlines_opportunity_user",
        ),
        (
            text(
                "INSERT INTO pages (user_id, opportunity_id, url) "
                "VALUES (:user_id, :opportunity_id, :url)"
            ),
            {"user_id": user_b, "opportunity_id": opportunity_a, "url": "https://example.test/x"},
            "fk_pages_opportunity_user",
        ),
        (
            text(
                "INSERT INTO documents (user_id, opportunity_id, name) "
                "VALUES (:user_id, :opportunity_id, :name)"
            ),
            {"user_id": user_b, "opportunity_id": opportunity_a, "name": "Transcript"},
            "fk_documents_opportunity_user",
        ),
        (
            text(
                "INSERT INTO documents (user_id, opportunity_id, deadline_id, name) "
                "VALUES (:user_id, :opportunity_id, :deadline_id, :name)"
            ),
            {
                "user_id": user_a,
                "opportunity_id": opportunity_a,
                "deadline_id": deadline_b,
                "name": "Reference",
            },
            "fk_documents_deadline_user",
        ),
        (
            text(
                "INSERT INTO reminder_rules (user_id, opportunity_id) "
                "VALUES (:user_id, :opportunity_id)"
            ),
            {"user_id": user_b, "opportunity_id": opportunity_a},
            "fk_reminder_rules_opportunity_user",
        ),
        (
            text(
                "INSERT INTO snapshots (user_id, page_id, content_hash, normalised_text) "
                "VALUES (:user_id, :page_id, :content_hash, :normalised_text)"
            ),
            {
                "user_id": user_b,
                "page_id": page_a,
                "content_hash": "0" * 64,
                "normalised_text": "text",
            },
            "fk_snapshots_page_user",
        ),
        (
            text(
                "INSERT INTO changes (user_id, opportunity_id, classification) "
                "VALUES (:user_id, :opportunity_id, 'deadline_changed')"
            ),
            {"user_id": user_b, "opportunity_id": opportunity_a},
            "fk_changes_opportunity_user",
        ),
        (
            text(
                "INSERT INTO changes (user_id, opportunity_id, page_id, classification) "
                "VALUES (:user_id, :opportunity_id, :page_id, 'content_minor')"
            ),
            {"user_id": user_a, "opportunity_id": opportunity_a, "page_id": page_b},
            "fk_changes_page_user",
        ),
        (
            text(
                "INSERT INTO changes (user_id, opportunity_id, deadline_id, classification) "
                "VALUES (:user_id, :opportunity_id, :deadline_id, 'deadline_changed')"
            ),
            {"user_id": user_a, "opportunity_id": opportunity_a, "deadline_id": deadline_b},
            "fk_changes_deadline_user",
        ),
        (
            text(
                "INSERT INTO notifications ("
                "user_id, opportunity_id, deadline_id, deadline_value, offset_days, channel"
                ") VALUES ("
                ":user_id, :opportunity_id, :deadline_id, '2031-12-28', 7, 'email')"
            ),
            {"user_id": user_b, "opportunity_id": opportunity_a, "deadline_id": deadline_a},
            r"fk_notifications_(opportunity|deadline)_user",
        ),
        (
            text(
                "INSERT INTO jobs (user_id, opportunity_id, type) "
                "VALUES (:user_id, :opportunity_id, 'check_page')"
            ),
            {"user_id": user_b, "opportunity_id": opportunity_a},
            "fk_jobs_opportunity_user",
        ),
    ]

    for statement, values, expected_constraint in cases:
        _assert_insert_rejected(engine, statement, values, expected_constraint)


def test_document_deadline_must_belong_to_same_opportunity(engine: Engine) -> None:
    user_id = _create_user(engine, "same-user")
    opportunity_one = _create_opportunity(engine, user_id, "One")
    opportunity_two = _create_opportunity(engine, user_id, "Two")
    deadline_two = _create_deadline(engine, user_id, opportunity_two)

    _assert_insert_rejected(
        engine,
        text(
            "INSERT INTO documents (user_id, opportunity_id, deadline_id, name) "
            "VALUES (:user_id, :opportunity_id, :deadline_id, :name)"
        ),
        {
            "user_id": user_id,
            "opportunity_id": opportunity_one,
            "deadline_id": deadline_two,
            "name": "Transcript",
        },
        "fk_documents_deadline_user",
    )


def test_job_with_opportunity_requires_user(engine: Engine) -> None:
    user_id = _create_user(engine, "job-user")
    opportunity_id = _create_opportunity(engine, user_id)

    _assert_insert_rejected(
        engine,
        text("INSERT INTO jobs (opportunity_id, type) VALUES (:opportunity_id, 'check_page')"),
        {"opportunity_id": opportunity_id},
        "ck_jobs_opportunity_requires_user",
    )


def test_notification_idempotency_unique_constraint(engine: Engine) -> None:
    user_id = _create_user(engine, "notify-user")
    opportunity_id = _create_opportunity(engine, user_id)
    deadline_id = _create_deadline(engine, user_id, opportunity_id)
    statement = text(
        "INSERT INTO notifications ("
        "user_id, opportunity_id, deadline_id, deadline_value, offset_days, channel"
        ") VALUES ("
        ":user_id, :opportunity_id, :deadline_id, :deadline_value, :offset_days, :channel)"
    )
    values = {
        "user_id": user_id,
        "opportunity_id": opportunity_id,
        "deadline_id": deadline_id,
        "deadline_value": "2031-12-28T00:00Z",
        "offset_days": 7,
        "channel": "email",
    }
    with engine.begin() as connection:
        connection.execute(statement, values)

    _assert_insert_rejected(engine, statement, values, "uq_notifications_idempotency")


def test_deleting_deadline_preserves_links_and_removes_notifications(engine: Engine) -> None:
    user_id = _create_user(engine, "delete-deadline")
    opportunity_id = _create_opportunity(engine, user_id)
    deadline_id = _create_deadline(engine, user_id, opportunity_id)

    with engine.begin() as connection:
        document_id = connection.execute(
            text(
                "INSERT INTO documents (user_id, opportunity_id, deadline_id, name) "
                "VALUES (:user_id, :opportunity_id, :deadline_id, 'Transcript') RETURNING id"
            ),
            {
                "user_id": user_id,
                "opportunity_id": opportunity_id,
                "deadline_id": deadline_id,
            },
        ).scalar_one()
        change_id = connection.execute(
            text(
                "INSERT INTO changes ("
                "user_id, opportunity_id, deadline_id, classification"
                ") VALUES (:user_id, :opportunity_id, :deadline_id, 'deadline_changed') "
                "RETURNING id"
            ),
            {
                "user_id": user_id,
                "opportunity_id": opportunity_id,
                "deadline_id": deadline_id,
            },
        ).scalar_one()
        connection.execute(
            text(
                "INSERT INTO notifications ("
                "user_id, opportunity_id, deadline_id, deadline_value, offset_days, channel"
                ") VALUES ("
                ":user_id, :opportunity_id, :deadline_id, '2031-12-28', 7, 'email')"
            ),
            {
                "user_id": user_id,
                "opportunity_id": opportunity_id,
                "deadline_id": deadline_id,
            },
        )

    with engine.begin() as connection:
        connection.execute(text("DELETE FROM deadlines WHERE id = :id"), {"id": deadline_id})

    with engine.connect() as connection:
        document = connection.execute(
            text("SELECT user_id, deadline_id FROM documents WHERE id = :id"),
            {"id": document_id},
        ).one()
        change = connection.execute(
            text("SELECT user_id, deadline_id FROM changes WHERE id = :id"), {"id": change_id}
        ).one()
        notification_count = connection.execute(
            text("SELECT count(*) FROM notifications")
        ).scalar_one()

    assert document.user_id == user_id
    assert document.deadline_id is None
    assert change.user_id == user_id
    assert change.deadline_id is None
    assert notification_count == 0


def test_deleting_user_cascades_all_owned_rows(engine: Engine) -> None:
    user_id = _create_user(engine, "cascade-user")
    opportunity_id = _create_opportunity(engine, user_id)
    deadline_id = _create_deadline(engine, user_id, opportunity_id)
    page_id = _create_page(engine, user_id, opportunity_id)

    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO sessions (user_id, token_hash, csrf_token_hash, expires_at) "
                "VALUES (:user_id, 'token-hash', 'csrf-hash', now() + interval '1 day')"
            ),
            {"user_id": user_id},
        )
        connection.execute(
            text(
                "INSERT INTO push_subscriptions (user_id, endpoint, p256dh, auth) "
                "VALUES (:user_id, 'https://push.example.test/1', 'key', 'auth')"
            ),
            {"user_id": user_id},
        )
        connection.execute(
            text(
                "INSERT INTO documents (user_id, opportunity_id, deadline_id, name) "
                "VALUES (:user_id, :opportunity_id, :deadline_id, 'Transcript')"
            ),
            {
                "user_id": user_id,
                "opportunity_id": opportunity_id,
                "deadline_id": deadline_id,
            },
        )
        connection.execute(
            text(
                "INSERT INTO snapshots (user_id, page_id, content_hash, normalised_text) "
                "VALUES (:user_id, :page_id, 'hash', 'text')"
            ),
            {"user_id": user_id, "page_id": page_id},
        )
        connection.execute(
            text(
                "INSERT INTO changes ("
                "user_id, opportunity_id, page_id, deadline_id, classification"
                ") VALUES (:user_id, :opportunity_id, :page_id, :deadline_id, 'deadline_changed')"
            ),
            {
                "user_id": user_id,
                "opportunity_id": opportunity_id,
                "page_id": page_id,
                "deadline_id": deadline_id,
            },
        )
        connection.execute(
            text(
                "INSERT INTO reminder_rules (user_id, opportunity_id) "
                "VALUES (:user_id, :opportunity_id)"
            ),
            {"user_id": user_id, "opportunity_id": opportunity_id},
        )
        connection.execute(
            text(
                "INSERT INTO notifications ("
                "user_id, opportunity_id, deadline_id, deadline_value, offset_days, channel"
                ") VALUES ("
                ":user_id, :opportunity_id, :deadline_id, '2031-12-28', 7, 'email')"
            ),
            {
                "user_id": user_id,
                "opportunity_id": opportunity_id,
                "deadline_id": deadline_id,
            },
        )
        connection.execute(
            text(
                "INSERT INTO jobs (user_id, opportunity_id, type) "
                "VALUES (:user_id, :opportunity_id, 'check_page')"
            ),
            {"user_id": user_id, "opportunity_id": opportunity_id},
        )

    with engine.begin() as connection:
        connection.execute(text("DELETE FROM users WHERE id = :id"), {"id": user_id})

    owned_table_counts = (
        ("sessions", text("SELECT count(*) FROM sessions")),
        ("push_subscriptions", text("SELECT count(*) FROM push_subscriptions")),
        ("opportunities", text("SELECT count(*) FROM opportunities")),
        ("deadlines", text("SELECT count(*) FROM deadlines")),
        ("documents", text("SELECT count(*) FROM documents")),
        ("pages", text("SELECT count(*) FROM pages")),
        ("snapshots", text("SELECT count(*) FROM snapshots")),
        ("changes", text("SELECT count(*) FROM changes")),
        ("reminder_rules", text("SELECT count(*) FROM reminder_rules")),
        ("notifications", text("SELECT count(*) FROM notifications")),
        ("jobs", text("SELECT count(*) FROM jobs")),
    )
    with engine.connect() as connection:
        for table, query in owned_table_counts:
            remaining = connection.execute(query).scalar_one()
            assert remaining == 0, table


def test_migrations_wait_on_transaction_advisory_lock(engine: Engine) -> None:
    config = _alembic_config()
    errors: list[BaseException] = []
    thread = threading.Thread(target=lambda: _run_upgrade(config, errors), daemon=True)

    with engine.connect() as locker:
        transaction = locker.begin()
        locker.execute(
            text("SELECT pg_advisory_xact_lock(:key)"),
            {"key": MIGRATION_ADVISORY_LOCK_KEY},
        )
        try:
            thread.start()
            waiting = 0
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                with engine.connect() as observer:
                    waiting = observer.execute(
                        text(
                            "SELECT count(*) FROM pg_locks "
                            "WHERE locktype = 'advisory' AND NOT granted"
                        )
                    ).scalar_one()
                if waiting:
                    break
                time.sleep(0.05)
            assert waiting >= 1, "migration did not wait for the advisory lock"
        finally:
            transaction.rollback()
            thread.join(timeout=10)

    assert not thread.is_alive()
    assert errors == []


def _run_upgrade(config: Config, errors: list[BaseException]) -> None:
    try:
        command.upgrade(config, "head")
    except BaseException as exc:  # pragma: no cover - surfaced by the assertion above
        errors.append(exc)
