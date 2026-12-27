"""Postgres integration tests for reminder scans, cancellation and bounded batches."""

from __future__ import annotations

import os
import threading
from collections.abc import Iterator
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest
from alembic.config import Config
from sqlalchemy import Engine, create_engine, select, text, update
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session as ORMSession
from sqlalchemy.orm import sessionmaker

from alembic import command
from app.core.config import get_settings
from app.db.models import Deadline, Job, Notification, Opportunity, ReminderRule, User
from app.db.session import _normalize_database_url, get_engine
from app.domain.reminders import deadline_value
from app.services.opportunities import (
    archive_opportunity,
    delete_deadline,
    update_deadline,
)
from app.services.reminders import (
    enqueue_hourly_reminder_scan,
    scan_deadlines_batch,
)

pytestmark = pytest.mark.integration

BACKEND_ROOT = Path(__file__).resolve().parents[2]
ALL_TABLES = (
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
TORONTO = ZoneInfo("America/Toronto")
NOW = datetime(2031, 1, 15, 10, 0, tzinfo=TORONTO)
CUTOFF = datetime(2031, 1, 20, 17, 0, tzinfo=TORONTO)


def _disposable_test_database_url() -> str:
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        if os.getenv("REQUIRE_POSTGRES") == "1":
            pytest.fail(
                "REQUIRE_POSTGRES=1 is set, but TEST_DATABASE_URL is not configured "
                "for reminder integration tests."
            )
        pytest.skip("TEST_DATABASE_URL not set; run with disposable Postgres in Docker/CI.")

    database_name = (make_url(_normalize_database_url(url)).database or "").lower()
    if "test" not in database_name:
        pytest.fail(
            "Refusing reminder integration tests: TEST_DATABASE_URL must point to a "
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
        get_engine.cache_clear()
        command.upgrade(_alembic_config(), "head")
        yield url
        get_engine.cache_clear()
        get_settings.cache_clear()


@pytest.fixture(scope="module")
def engine(database_url: str) -> Iterator[Engine]:
    test_engine = create_engine(_normalize_database_url(database_url), pool_pre_ping=True)
    yield test_engine
    test_engine.dispose()


@pytest.fixture(autouse=True)
def _clean_database(engine: Engine) -> Iterator[None]:
    table_list = ", ".join(ALL_TABLES)
    with engine.begin() as connection:
        connection.execute(text(f"TRUNCATE TABLE {table_list} RESTART IDENTITY CASCADE"))
    yield


@pytest.fixture
def session_factory(engine: Engine) -> sessionmaker[ORMSession]:
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def _seed(
    session: ORMSession,
    *,
    user_zone: str | None = "America/Toronto",
    status: str = "interested",
    archived: bool = False,
    kind: str = "final",
    cutoff: datetime = CUTOFF,
    channels: list[str] | None = None,
    offsets: list[int] | None = None,
    rule_enabled: bool = True,
    with_rule: bool = False,
) -> tuple[User, Opportunity, Deadline]:
    user = User(
        id=uuid4(),
        google_sub=f"sub-{uuid4()}",
        email=f"{uuid4()}@example.test",
        display_name=None,
        avatar_url=None,
        time_zone=user_zone,
        calendar_token_hash=None,
    )
    opportunity = Opportunity(
        id=uuid4(),
        user_id=user.id,
        title="Programme",
        organisation=None,
        type=None,
        status=status,
        tags=[],
        notes=None,
        source_url=None,
        archived_at=datetime.now(UTC) if archived else None,
    )
    local = cutoff.astimezone(TORONTO)
    deadline = Deadline(
        id=uuid4(),
        user_id=user.id,
        opportunity_id=opportunity.id,
        kind=kind,
        local_year=local.year,
        local_month=local.month,
        local_day=local.day,
        local_time=time(local.hour, local.minute),
        time_zone="America/Toronto",
        utc_instant=cutoff.astimezone(UTC),
        state="confirmed",
        source_snippet=None,
    )
    # This schema uses composite FKs without ORM relationships, so SQLAlchemy
    # does not infer instance insert order. Flush each parent before adding
    # rows that reference it.
    session.add(user)
    session.flush()
    session.add(opportunity)
    session.flush()
    session.add(deadline)
    if with_rule or channels is not None or offsets is not None or not rule_enabled:
        session.add(
            ReminderRule(
                id=uuid4(),
                user_id=user.id,
                opportunity_id=opportunity.id,
                offsets_days=[30, 14, 7, 3, 1] if offsets is None else offsets,
                channels=["email", "web_push"] if channels is None else channels,
                enabled=rule_enabled,
            )
        )
    session.commit()
    return user, opportunity, deadline


def _notifications(session: ORMSession, deadline_id: UUID) -> list[Notification]:
    session.expire_all()
    return list(
        session.scalars(
            select(Notification)
            .where(Notification.deadline_id == deadline_id)
            .order_by(Notification.channel, Notification.offset_days)
        ).all()
    )


def test_scan_materializes_one_catch_up_future_offsets_and_is_idempotent(
    session_factory: sessionmaker[ORMSession],
) -> None:
    with session_factory() as session:
        _, _, deadline = _seed(session)
        first = scan_deadlines_batch(session, now=NOW)
        session.commit()
        assert first.created == 6
        second = scan_deadlines_batch(session, now=NOW)
        session.commit()
        assert second.created == 0
        rows = _notifications(session, deadline.id)

    assert len(rows) == 6
    for channel in ("email", "web_push"):
        channel_rows = [row for row in rows if row.channel == channel]
        assert [row.offset_days for row in channel_rows] == [1, 3, 5]
        assert all(row.status == "pending" for row in channel_rows)
        by_offset = {row.offset_days: row for row in channel_rows}
        assert by_offset[5].scheduled_for == NOW.astimezone(UTC)
        assert by_offset[3].scheduled_for == datetime(2031, 1, 17, 9, 0, tzinfo=TORONTO).astimezone(
            UTC
        )
        assert by_offset[1].scheduled_for == datetime(2031, 1, 19, 9, 0, tzinfo=TORONTO).astimezone(
            UTC
        )


def test_scan_uses_default_reminders_for_user_without_saved_rule(
    session_factory: sessionmaker[ORMSession],
) -> None:
    with session_factory() as session:
        user, opportunity, deadline = _seed(session, with_rule=False)
        assert user.time_zone == "America/Toronto"
        saved_rule = session.scalar(
            select(ReminderRule).where(
                ReminderRule.user_id == user.id,
                ReminderRule.opportunity_id == opportunity.id,
            )
        )
        assert saved_rule is None
        outcome = scan_deadlines_batch(session, now=NOW)
        session.commit()
        assert outcome.created == 6
        rows = _notifications(session, deadline.id)

    assert {(row.channel, row.offset_days) for row in rows} == {
        ("email", 5),
        ("email", 3),
        ("email", 1),
        ("web_push", 5),
        ("web_push", 3),
        ("web_push", 1),
    }


def test_scan_holds_missing_zone_and_skips_ineligible_statuses_results_and_archived(
    session_factory: sessionmaker[ORMSession],
) -> None:
    with session_factory() as session:
        _, _, no_zone = _seed(session, user_zone=None)
        _, _, archived = _seed(session, archived=True)
        _, _, result_deadline = _seed(session, kind="result")
        for status in (
            "submitted",
            "result_awaited",
            "accepted",
            "rejected",
            "closed",
        ):
            _seed(session, status=status)
        outcome = scan_deadlines_batch(session, now=NOW)
        session.commit()
        assert outcome.created == 0
        for deadline in (no_zone, archived, result_deadline):
            assert _notifications(session, deadline.id) == []


def test_scan_rechecks_eligibility_and_deletes_pending_rows(
    session_factory: sessionmaker[ORMSession],
) -> None:
    with session_factory() as session:
        user, _, deadline = _seed(session)
        scan_deadlines_batch(session, now=NOW)
        session.commit()
        assert len(_notifications(session, deadline.id)) == 6
        user.time_zone = None
        session.commit()
        outcome = scan_deadlines_batch(session, now=NOW)
        session.commit()
        assert outcome.created == 0
        assert _notifications(session, deadline.id) == []


def test_scan_supersedes_missed_pending_backlog_and_keeps_one_due_row(
    session_factory: sessionmaker[ORMSession],
) -> None:
    with session_factory() as session:
        _, _, deadline = _seed(session, channels=["email"], with_rule=True)
        value = deadline_value(
            kind=deadline.kind,
            local_year=deadline.local_year,
            local_month=deadline.local_month,
            local_day=deadline.local_day,
            local_time=deadline.local_time,
            time_zone=deadline.time_zone,
            utc_instant=deadline.utc_instant,
        )
        for offset, scheduled in (
            (7, datetime(2031, 1, 13, 9, 0, tzinfo=TORONTO)),
            (3, datetime(2031, 1, 17, 9, 0, tzinfo=TORONTO)),
            (1, datetime(2031, 1, 19, 9, 0, tzinfo=TORONTO)),
        ):
            session.add(
                Notification(
                    id=uuid4(),
                    user_id=deadline.user_id,
                    opportunity_id=deadline.opportunity_id,
                    deadline_id=deadline.id,
                    deadline_value=value,
                    offset_days=offset,
                    channel="email",
                    status="pending",
                    scheduled_for=scheduled.astimezone(UTC),
                )
            )
        session.commit()
        now = datetime(2031, 1, 19, 10, 0, tzinfo=TORONTO)
        outcome = scan_deadlines_batch(session, now=now)
        session.commit()
        rows = _notifications(session, deadline.id)

    by_offset = {row.offset_days: row for row in rows}
    assert by_offset[1].status == "pending"
    assert by_offset[3].status == "skipped"
    assert by_offset[3].last_error_code == "superseded_by_catch_up"
    assert by_offset[7].status == "skipped"
    assert outcome.created == 0


def test_edit_and_archive_cancel_pending_but_preserve_sent_rows(
    session_factory: sessionmaker[ORMSession],
) -> None:
    with session_factory() as session:
        user, opportunity, deadline = _seed(session, channels=["email"], with_rule=True)
        scan_deadlines_batch(session, now=NOW)
        session.commit()
        rows = _notifications(session, deadline.id)
        session.execute(
            update(Notification)
            .where(Notification.id == rows[0].id)
            .values(status="sent", sent_at=datetime.now(UTC))
        )
        session.commit()

        update_deadline(
            session,
            user_id=user.id,
            deadline_id=deadline.id,
            changes={"source_snippet": "Edited deadline"},
        )
        remaining = _notifications(session, deadline.id)
        assert [row.status for row in remaining] == ["sent"]

        scan_deadlines_batch(session, now=NOW)
        session.commit()
        assert any(row.status == "pending" for row in _notifications(session, deadline.id))

        archive_opportunity(session, user_id=user.id, opportunity_id=opportunity.id)
        assert [row.status for row in _notifications(session, deadline.id)] == ["sent"]


def test_scan_bounded_batches_reach_every_deadline(
    session_factory: sessionmaker[ORMSession],
) -> None:
    with session_factory() as session:
        seeded = [_seed(session, channels=["email"], with_rule=True)[2] for _ in range(5)]
        cursor: UUID | None = None
        processed = 0
        batches = 0
        while True:
            result = scan_deadlines_batch(session, after_id=cursor, now=NOW, batch_size=2)
            session.commit()
            processed += result.processed
            batches += 1
            if result.next_after_id is None:
                break
            assert result.next_after_id != cursor
            cursor = result.next_after_id
        assert batches == 3
        assert processed == 5
        for deadline in seeded:
            assert len(_notifications(session, deadline.id)) == 3


def test_concurrent_scans_do_not_duplicate_notifications(
    session_factory: sessionmaker[ORMSession],
) -> None:
    with session_factory() as session:
        _, _, deadline = _seed(session)
    barrier = threading.Barrier(2)
    errors: list[BaseException] = []

    def run_scan() -> None:
        try:
            with session_factory() as session:
                barrier.wait(timeout=5)
                scan_deadlines_batch(session, now=NOW)
                session.commit()
        except BaseException as exc:  # pragma: no cover - assertion below reports
            errors.append(exc)

    threads = [threading.Thread(target=run_scan) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=15)
    assert all(not thread.is_alive() for thread in threads)
    assert errors == []
    with session_factory() as session:
        rows = _notifications(session, deadline.id)
    assert len(rows) == 6


def test_hourly_scan_job_enqueue_is_idempotent_per_hour(
    session_factory: sessionmaker[ORMSession],
) -> None:
    with session_factory() as session:
        first = enqueue_hourly_reminder_scan(session, now=NOW)
        second = enqueue_hourly_reminder_scan(session, now=NOW + timedelta(minutes=20))
        third = enqueue_hourly_reminder_scan(session, now=NOW + timedelta(hours=1))
        session.commit()
        jobs = list(session.scalars(select(Job).order_by(Job.id)).all())
        assert first == second
        assert first != third
        assert len(jobs) == 2
        assert all(job.type == "reminder_scan" for job in jobs)


def test_delete_deadline_removes_pending_rows(
    session_factory: sessionmaker[ORMSession],
) -> None:
    with session_factory() as session:
        user, _, deadline = _seed(session, channels=["email"], with_rule=True)
        scan_deadlines_batch(session, now=NOW)
        session.commit()
        assert _notifications(session, deadline.id) != []
        delete_deadline(session, user_id=user.id, deadline_id=deadline.id)
        remaining = list(
            session.scalars(
                select(Notification).where(Notification.deadline_id == deadline.id)
            ).all()
        )
        assert remaining == []
