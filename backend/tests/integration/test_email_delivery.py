"""Postgres integration tests for account email settings and Brevo dispatch.

These tests require an explicit disposable ``TEST_DATABASE_URL`` whose database
name contains ``test``. They never call the real Brevo API.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest
from alembic.config import Config
from sqlalchemy import Engine, create_engine, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session as ORMSession
from sqlalchemy.orm import sessionmaker

from alembic import command
from app.adapters.brevo import (
    BrevoOutcomeUnknownError,
    BrevoTemporaryError,
)
from app.core.config import Settings, get_settings
from app.db.models import (
    Deadline,
    Job,
    Notification,
    Opportunity,
    RateLimit,
    ReminderRule,
    User,
)
from app.db.session import _normalize_database_url, get_engine
from app.domain.email import OPT_OUT_INSTRUCTIONS
from app.domain.reminders import deadline_value
from app.services import reminders as reminders_module
from app.services.email import (
    DAILY_EMAIL_BUCKET,
    EmailError,
    send_test_email_for_user,
)
from app.services.jobs import JobContext
from app.services.reminders import (
    EmailDispatchResult,
    dispatch_due_email_reminders,
    handle_reminder_scan,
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
                "for email integration tests."
            )
        pytest.skip("TEST_DATABASE_URL not set; run with disposable Postgres in Docker/CI.")

    database_name = (make_url(_normalize_database_url(url)).database or "").lower()
    if "test" not in database_name:
        pytest.fail(
            "Refusing email integration tests: TEST_DATABASE_URL must point to a "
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
    cutoff: datetime = CUTOFF,
    channels: list[str] | None = None,
    email_reminders_enabled: bool = True,
    user_zone: str | None = "America/Toronto",
) -> tuple[User, Opportunity, Deadline]:
    user = User(
        id=uuid4(),
        google_sub=f"sub-{uuid4()}",
        email=f"{uuid4()}@example.test",
        display_name="Ada",
        avatar_url=None,
        time_zone=user_zone,
        calendar_token_hash=None,
        email_reminders_enabled=email_reminders_enabled,
    )
    opportunity = Opportunity(
        id=uuid4(),
        user_id=user.id,
        title="Programme",
        organisation=None,
        type=None,
        status="interested",
        tags=[],
        notes=None,
        source_url=None,
        archived_at=None,
    )
    local = cutoff.astimezone(TORONTO)
    deadline = Deadline(
        id=uuid4(),
        user_id=user.id,
        opportunity_id=opportunity.id,
        kind="final",
        local_year=local.year,
        local_month=local.month,
        local_day=local.day,
        local_time=time(local.hour, local.minute),
        time_zone="America/Toronto",
        utc_instant=cutoff.astimezone(UTC),
        state="confirmed",
        source_snippet=None,
    )
    session.add(user)
    session.flush()
    session.add(opportunity)
    session.flush()
    session.add(deadline)
    if channels is not None:
        session.add(
            ReminderRule(
                id=uuid4(),
                user_id=user.id,
                opportunity_id=opportunity.id,
                offsets_days=[30, 14, 7, 3, 1],
                channels=channels,
                enabled=True,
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


def _email_row(session: ORMSession, deadline_id: UUID, offset_days: int) -> Notification:
    rows = _notifications(session, deadline_id)
    matches = [row for row in rows if row.channel == "email" and row.offset_days == offset_days]
    assert len(matches) == 1
    return matches[0]


def _deadline_value(deadline: Deadline) -> str:
    return deadline_value(
        kind=deadline.kind,
        local_year=deadline.local_year,
        local_month=deadline.local_month,
        local_day=deadline.local_day,
        local_time=deadline.local_time,
        time_zone=deadline.time_zone,
        utc_instant=deadline.utc_instant,
    )


def _add_pending_email(
    session: ORMSession,
    *,
    user: User,
    opportunity: Opportunity,
    deadline: Deadline,
    offset_days: int,
    scheduled_for: datetime,
    status: str = "pending",
    attempt_count: int = 0,
    attempt_started_at: datetime | None = None,
    next_attempt_at: datetime | None = None,
) -> Notification:
    row = Notification(
        id=uuid4(),
        user_id=user.id,
        opportunity_id=opportunity.id,
        deadline_id=deadline.id,
        deadline_value=_deadline_value(deadline),
        offset_days=offset_days,
        channel="email",
        status=status,
        scheduled_for=scheduled_for.astimezone(UTC),
        attempt_count=attempt_count,
        attempt_started_at=(
            attempt_started_at.astimezone(UTC) if attempt_started_at is not None else None
        ),
        next_attempt_at=next_attempt_at.astimezone(UTC) if next_attempt_at is not None else None,
    )
    session.add(row)
    return row


def _enabled_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "email_sending_enabled": True,
        "email_daily_limit": 300,
        "email_max_attempts": 5,
        "email_retry_base_seconds": 300,
        "email_retry_max_seconds": 3600,
        "email_claim_lease_seconds": 300,
        "allowed_origins": "https://duewatch.example",
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


class _RecordingEmailClient:
    def __init__(self, outcomes: list[Exception | None] | None = None) -> None:
        self.attempts: list[dict[str, str | None]] = []
        self._outcomes = list(outcomes or [])

    def send_email(
        self,
        *,
        to_email: str,
        to_name: str | None,
        subject: str,
        html_content: str,
        text_content: str,
    ) -> str:
        self.attempts.append(
            {
                "to_email": to_email,
                "to_name": to_name,
                "subject": subject,
                "html_content": html_content,
                "text_content": text_content,
            }
        )
        outcome = self._outcomes.pop(0) if self._outcomes else None
        if outcome is not None:
            raise outcome
        return f"message-{len(self.attempts)}"


def _daily_quota_count(session: ORMSession) -> int:
    session.expire_all()
    count = session.scalar(
        select(RateLimit.count).where(RateLimit.bucket_key == DAILY_EMAIL_BUCKET)
    )
    return int(count or 0)


def test_scan_with_email_switch_off_skips_email_even_without_saved_rule(
    session_factory: sessionmaker[ORMSession],
) -> None:
    with session_factory() as session:
        user, opportunity, deadline = _seed(session, email_reminders_enabled=False)
        opportunity_id = opportunity.id
        deadline_id = deadline.id
        deadline_opportunity_id = deadline.opportunity_id
        rule = session.scalar(select(ReminderRule).where(ReminderRule.user_id == user.id))
        assert rule is None
        outcome = scan_deadlines_batch(session, now=NOW)
        session.commit()
        rows = _notifications(session, deadline_id)

    assert outcome.created == 3
    assert {row.channel for row in rows} == {"web_push"}
    assert all(row.status == "pending" for row in rows)
    assert opportunity_id == deadline_opportunity_id


def test_scan_with_email_disabled_leaves_pending_web_push_rows_untouched(
    session_factory: sessionmaker[ORMSession],
) -> None:
    with session_factory() as session:
        user, opportunity, deadline = _seed(
            session,
            channels=["email"],
            email_reminders_enabled=False,
        )
        web_push = Notification(
            id=uuid4(),
            user_id=user.id,
            opportunity_id=opportunity.id,
            deadline_id=deadline.id,
            deadline_value=_deadline_value(deadline),
            offset_days=5,
            channel="web_push",
            status="pending",
            scheduled_for=datetime(2031, 1, 15, 9, 0, tzinfo=TORONTO).astimezone(UTC),
        )
        session.add(web_push)
        session.commit()
        web_push_id = web_push.id

        outcome = scan_deadlines_batch(session, now=NOW)
        session.commit()
        rows = _notifications(session, deadline.id)

        assert outcome.created == 0
        assert [row.id for row in rows] == [web_push_id]
        assert rows[0].channel == "web_push"
        assert rows[0].status == "pending"
        assert rows[0].last_error_code is None
        assert rows[0].attempt_count == 0


def test_dispatch_disabled_flag_sends_nothing_and_touches_no_rows(
    session_factory: sessionmaker[ORMSession],
) -> None:
    with session_factory() as session:
        _, _, deadline = _seed(session)
        scan_deadlines_batch(session, now=NOW)
        session.commit()
        before = {
            row.id: (
                row.status,
                row.attempt_count,
                row.sent_at,
                row.last_error_code,
                row.attempt_started_at,
                row.next_attempt_at,
            )
            for row in _notifications(session, deadline.id)
        }
        client = _RecordingEmailClient()
        result = dispatch_due_email_reminders(
            session,
            settings=Settings(),
            client=client,
            now=NOW,
        )
        session.commit()

        assert result == EmailDispatchResult()
        assert client.attempts == []
        assert _daily_quota_count(session) == 0
        after = {
            row.id: (
                row.status,
                row.attempt_count,
                row.sent_at,
                row.last_error_code,
                row.attempt_started_at,
                row.next_attempt_at,
            )
            for row in _notifications(session, deadline.id)
        }
        assert after == before


def test_dispatch_sends_due_email_only_and_leaves_web_push_rows_untouched(
    session_factory: sessionmaker[ORMSession],
) -> None:
    with session_factory() as session:
        user, _, deadline = _seed(session)
        scan_deadlines_batch(session, now=NOW)
        session.commit()
        web_push_before = {
            row.id: (
                row.status,
                row.sent_at,
                row.last_error_code,
                row.attempt_count,
                row.attempt_started_at,
                row.next_attempt_at,
            )
            for row in _notifications(session, deadline.id)
            if row.channel == "web_push"
        }
        client = _RecordingEmailClient()
        result = dispatch_due_email_reminders(
            session,
            settings=_enabled_settings(),
            client=client,
            now=NOW,
        )
        session.commit()
        rows = _notifications(session, deadline.id)

        assert result == EmailDispatchResult(
            processed=1,
            attempted=1,
            sent=1,
            last_processed_id=result.last_processed_id,
        )
        assert result.last_processed_id is not None
        assert len(client.attempts) == 1
        call = client.attempts[0]
        assert call["to_email"] == user.email
        assert call["subject"] == "DueWatch: Programme 5 days left"
        assert "5 days left" in str(call["text_content"])
        assert "5 days left" in str(call["html_content"])
        assert OPT_OUT_INSTRUCTIONS in str(call["text_content"])
        assert OPT_OUT_INSTRUCTIONS in str(call["html_content"])
        assert "https://duewatch.example/settings" in str(call["text_content"])

        email_rows = {row.offset_days: row for row in rows if row.channel == "email"}
        assert set(email_rows) == {1, 3, 5}
        sent_row = email_rows[5]
        assert sent_row.id == result.last_processed_id
        assert sent_row.status == "sent"
        assert sent_row.attempt_count == 1
        assert sent_row.attempt_started_at is None
        assert sent_row.next_attempt_at is None
        assert sent_row.last_error_code is None
        assert sent_row.sent_at == NOW.astimezone(UTC)
        for offset in (1, 3):
            assert email_rows[offset].status == "pending"
            assert email_rows[offset].attempt_count == 0

        web_push_after = {
            row.id: (
                row.status,
                row.sent_at,
                row.last_error_code,
                row.attempt_count,
                row.attempt_started_at,
                row.next_attempt_at,
            )
            for row in rows
            if row.channel == "web_push"
        }
        assert web_push_after == web_push_before
        assert _daily_quota_count(session) == 1

        repeat = dispatch_due_email_reminders(
            session,
            settings=_enabled_settings(),
            client=client,
            now=NOW,
        )
        session.commit()
        assert repeat.processed == 0
        assert repeat.attempted == 0
        assert len(client.attempts) == 1


def test_dispatch_retries_temporary_429_with_backoff_then_sends(
    session_factory: sessionmaker[ORMSession],
) -> None:
    with session_factory() as session:
        _, _, deadline = _seed(session, channels=["email"])
        scan_deadlines_batch(session, now=NOW)
        session.commit()
        client = _RecordingEmailClient(
            [BrevoTemporaryError("provider_rate_limited", retry_after_seconds=900), None]
        )
        settings = _enabled_settings()

        first = dispatch_due_email_reminders(
            session,
            settings=settings,
            client=client,
            now=NOW,
        )
        session.commit()
        row = _email_row(session, deadline.id, offset_days=5)
        assert first.deferred == 1
        assert first.failed == 0
        assert first.sent == 0
        assert row.status == "pending"
        assert row.attempt_count == 1
        assert row.last_error_code == "provider_rate_limited"
        assert row.attempt_started_at is None
        assert row.next_attempt_at == (NOW + timedelta(seconds=900)).astimezone(UTC)
        assert len(client.attempts) == 1

        too_early = dispatch_due_email_reminders(
            session,
            settings=settings,
            client=client,
            now=NOW + timedelta(seconds=899),
        )
        session.commit()
        assert too_early.processed == 0
        assert len(client.attempts) == 1

        second = dispatch_due_email_reminders(
            session,
            settings=settings,
            client=client,
            now=NOW + timedelta(seconds=900),
        )
        session.commit()
        row = _email_row(session, deadline.id, offset_days=5)
        assert second.sent == 1
        assert row.status == "sent"
        assert row.attempt_count == 2
        assert row.last_error_code is None
        assert row.next_attempt_at is None
        assert row.sent_at == (NOW + timedelta(seconds=900)).astimezone(UTC)
        assert len(client.attempts) == 2
        assert _daily_quota_count(session) == 2


def test_dispatch_stops_retrying_after_max_attempts(
    session_factory: sessionmaker[ORMSession],
) -> None:
    with session_factory() as session:
        _, _, deadline = _seed(session, channels=["email"])
        scan_deadlines_batch(session, now=NOW)
        session.commit()
        client = _RecordingEmailClient(
            [
                BrevoTemporaryError("provider_unavailable"),
                BrevoTemporaryError("provider_unavailable"),
            ]
        )
        settings = _enabled_settings(email_max_attempts=2)

        first = dispatch_due_email_reminders(
            session,
            settings=settings,
            client=client,
            now=NOW,
        )
        session.commit()
        row = _email_row(session, deadline.id, offset_days=5)
        assert first.deferred == 1
        assert row.status == "pending"
        assert row.attempt_count == 1
        assert row.next_attempt_at == (NOW + timedelta(seconds=300)).astimezone(UTC)

        second = dispatch_due_email_reminders(
            session,
            settings=settings,
            client=client,
            now=NOW + timedelta(seconds=300),
        )
        session.commit()
        row = _email_row(session, deadline.id, offset_days=5)
        assert second.failed == 1
        assert row.status == "failed"
        assert row.attempt_count == 2
        assert row.last_error_code == "provider_unavailable"
        assert row.next_attempt_at is None
        assert row.attempt_started_at is None

        later = dispatch_due_email_reminders(
            session,
            settings=settings,
            client=client,
            now=NOW + timedelta(hours=2),
        )
        session.commit()
        assert later.processed == 0
        assert len(client.attempts) == 2


def test_dispatch_never_retries_unknown_outcomes_or_stale_claims(
    session_factory: sessionmaker[ORMSession],
) -> None:
    with session_factory() as session:
        _, _, deadline = _seed(session, channels=["email"])
        scan_deadlines_batch(session, now=NOW)
        session.commit()
        client = _RecordingEmailClient([BrevoOutcomeUnknownError()])
        settings = _enabled_settings()

        first = dispatch_due_email_reminders(
            session,
            settings=settings,
            client=client,
            now=NOW,
        )
        session.commit()
        row = _email_row(session, deadline.id, offset_days=5)
        assert first.failed == 1
        assert row.status == "failed"
        assert row.last_error_code == "send_outcome_unknown"
        assert row.attempt_count == 1
        assert row.attempt_started_at is None
        assert row.next_attempt_at is None
        assert len(client.attempts) == 1

        later = dispatch_due_email_reminders(
            session,
            settings=settings,
            client=client,
            now=NOW + timedelta(hours=2),
        )
        session.commit()
        assert later.processed == 0
        assert len(client.attempts) == 1

    with session_factory() as session:
        user, opportunity, deadline = _seed(session, channels=["email"])
        stale = _add_pending_email(
            session,
            user=user,
            opportunity=opportunity,
            deadline=deadline,
            offset_days=5,
            scheduled_for=NOW - timedelta(hours=2),
            status="sending",
            attempt_count=1,
            attempt_started_at=NOW - timedelta(minutes=10),
        )
        session.commit()
        stale_id = stale.id
        client = _RecordingEmailClient()
        result = dispatch_due_email_reminders(
            session,
            settings=_enabled_settings(email_claim_lease_seconds=300),
            client=client,
            now=NOW,
        )
        session.commit()
        row = _notifications(session, deadline.id)[0]

        assert result.stale_recovered == 1
        assert result.attempted == 0
        assert client.attempts == []
        assert row.id == stale_id
        assert row.status == "failed"
        assert row.last_error_code == "send_outcome_unknown"
        assert row.attempt_count == 1
        assert row.attempt_started_at is None
        assert row.next_attempt_at is None


def test_first_enable_collapses_backlog_to_one_catch_up_and_skips_expired(
    session_factory: sessionmaker[ORMSession],
) -> None:
    with session_factory() as session:
        user, opportunity, deadline = _seed(session, channels=["email"])
        for offset, scheduled in (
            (30, datetime(2030, 12, 21, 9, 0, tzinfo=TORONTO)),
            (14, datetime(2031, 1, 6, 9, 0, tzinfo=TORONTO)),
            (7, datetime(2031, 1, 13, 9, 0, tzinfo=TORONTO)),
        ):
            _add_pending_email(
                session,
                user=user,
                opportunity=opportunity,
                deadline=deadline,
                offset_days=offset,
                scheduled_for=scheduled,
            )
        future = _add_pending_email(
            session,
            user=user,
            opportunity=opportunity,
            deadline=deadline,
            offset_days=1,
            scheduled_for=datetime(2031, 1, 19, 9, 0, tzinfo=TORONTO),
        )
        expired_user, expired_opportunity, expired_deadline = _seed(
            session,
            channels=["email"],
            cutoff=NOW - timedelta(hours=2),
        )
        _add_pending_email(
            session,
            user=expired_user,
            opportunity=expired_opportunity,
            deadline=expired_deadline,
            offset_days=5,
            scheduled_for=NOW - timedelta(hours=3),
        )
        session.commit()
        future_id = future.id

        client = _RecordingEmailClient()
        result = dispatch_due_email_reminders(
            session,
            settings=_enabled_settings(),
            client=client,
            now=NOW,
        )
        session.commit()
        rows = {row.offset_days: row for row in _notifications(session, deadline.id)}
        expired_rows = _notifications(session, expired_deadline.id)

        assert result.processed == 2
        assert result.sent == 1
        assert result.skipped == 1
        assert result.superseded == 2
        assert len(client.attempts) == 1
        call = client.attempts[0]
        assert call["to_email"] == user.email
        assert "5 days left" in str(call["subject"])
        assert "5 days left" in str(call["text_content"])
        assert rows[7].status == "sent"
        assert rows[7].attempt_count == 1
        assert rows[30].status == "skipped"
        assert rows[30].last_error_code == "superseded_by_catch_up"
        assert rows[14].status == "skipped"
        assert rows[14].last_error_code == "superseded_by_catch_up"
        assert rows[1].id == future_id
        assert rows[1].status == "pending"
        assert rows[1].attempt_count == 0
        assert len(expired_rows) == 1
        assert expired_rows[0].status == "skipped"
        assert expired_rows[0].last_error_code == "deadline_passed"
        assert expired_rows[0].attempt_count == 0


def test_dispatch_respects_shared_daily_quota_and_test_email_cap(
    session_factory: sessionmaker[ORMSession],
) -> None:
    with session_factory() as session:
        _, _, deadline_one = _seed(session, channels=["email"])
        _, _, deadline_two = _seed(session, channels=["email"])
        scan_deadlines_batch(session, now=NOW)
        session.commit()
        settings = _enabled_settings(email_daily_limit=1)
        client = _RecordingEmailClient()

        result = dispatch_due_email_reminders(
            session,
            settings=settings,
            client=client,
            now=NOW,
        )
        session.commit()
        assert result.sent == 1
        assert result.cap_reached is True
        assert len(client.attempts) == 1
        rows = _notifications(session, deadline_one.id) + _notifications(session, deadline_two.id)
        states = [row.status for row in rows]
        assert states.count("sent") == 1
        assert states.count("pending") == 5
        capped = [
            row
            for row in rows
            if row.status == "pending" and row.scheduled_for <= NOW.astimezone(UTC)
        ]
        assert len(capped) == 1
        assert capped[0].next_attempt_at == datetime(2031, 1, 16, 0, 0, tzinfo=UTC)
        future_pending = [
            row
            for row in rows
            if row.status == "pending" and row.scheduled_for > NOW.astimezone(UTC)
        ]
        assert all(row.next_attempt_at is None for row in future_pending)
        assert _daily_quota_count(session) == 1

        test_user, _, _ = _seed(session, email_reminders_enabled=False)
        with pytest.raises(EmailError) as exc_info:
            send_test_email_for_user(
                session,
                user=test_user,
                settings=settings,
                now=NOW,
                client=client,
            )
        assert exc_info.value.status_code == 429
        assert exc_info.value.code == "email_daily_cap_reached"
        assert len(client.attempts) == 1
        assert _daily_quota_count(session) == 1


def test_dispatch_defers_outside_daytime_and_rechecks_live_eligibility(
    session_factory: sessionmaker[ORMSession],
) -> None:
    late = datetime(2031, 1, 15, 23, 0, tzinfo=TORONTO)
    with session_factory() as session:
        user, opportunity, deadline = _seed(session, channels=["email"])
        _add_pending_email(
            session,
            user=user,
            opportunity=opportunity,
            deadline=deadline,
            offset_days=5,
            scheduled_for=datetime(2031, 1, 15, 9, 0, tzinfo=TORONTO),
        )
        session.commit()
        client = _RecordingEmailClient()
        settings = _enabled_settings()

        night = dispatch_due_email_reminders(
            session,
            settings=settings,
            client=client,
            now=late,
        )
        session.commit()
        row = _notifications(session, deadline.id)[0]
        next_morning = datetime(2031, 1, 16, 9, 0, tzinfo=TORONTO).astimezone(UTC)
        assert night.deferred == 1
        assert client.attempts == []
        assert row.status == "pending"
        assert row.last_error_code == "outside_daytime"
        assert row.next_attempt_at == next_morning

        morning = dispatch_due_email_reminders(
            session,
            settings=settings,
            client=client,
            now=next_morning,
        )
        session.commit()
        row = _notifications(session, deadline.id)[0]
        assert morning.sent == 1
        assert len(client.attempts) == 1
        assert "4 days left" in str(client.attempts[0]["subject"])
        assert row.status == "sent"

    with session_factory() as session:
        user, opportunity, deadline = _seed(session, channels=["email"])
        scan_deadlines_batch(session, now=NOW)
        opportunity.status = "submitted"
        session.commit()
        client = _RecordingEmailClient()
        result = dispatch_due_email_reminders(
            session,
            settings=_enabled_settings(),
            client=client,
            now=NOW,
        )
        session.commit()
        row = _email_row(session, deadline.id, offset_days=5)
        assert result.sent == 0
        assert result.skipped == 1
        assert client.attempts == []
        assert row.status == "skipped"
        assert row.last_error_code == "status_ineligible"
        assert row.attempt_count == 0


def test_test_email_uses_only_own_address_works_with_flags_off_and_rate_limits(
    session_factory: sessionmaker[ORMSession],
) -> None:
    with session_factory() as session:
        user, _, _ = _seed(session, email_reminders_enabled=False)
        client = _RecordingEmailClient()
        settings = Settings(
            email_sending_enabled=False,
            email_daily_limit=300,
            allowed_origins="https://duewatch.example",
        )

        for _ in range(3):
            send_test_email_for_user(
                session,
                user=user,
                settings=settings,
                now=NOW,
                client=client,
            )

        assert len(client.attempts) == 3
        assert all(call["to_email"] == user.email for call in client.attempts)
        assert all(OPT_OUT_INSTRUCTIONS in str(call["text_content"]) for call in client.attempts)
        assert client.attempts[0]["subject"] == "DueWatch test email"
        assert _daily_quota_count(session) == 3
        assert user.email_reminders_enabled is False

        with pytest.raises(EmailError) as exc_info:
            send_test_email_for_user(
                session,
                user=user,
                settings=settings,
                now=NOW,
                client=client,
            )
        assert exc_info.value.status_code == 429
        assert exc_info.value.code == "test_email_rate_limited"
        assert len(client.attempts) == 3
        assert _daily_quota_count(session) == 3


def test_test_email_requires_brevo_configuration_before_consuming_quota(
    session_factory: sessionmaker[ORMSession],
) -> None:
    with session_factory() as session:
        user, _, _ = _seed(session)
        with pytest.raises(EmailError) as exc_info:
            send_test_email_for_user(
                session,
                user=user,
                settings=Settings(),
                now=NOW,
            )
        assert exc_info.value.status_code == 503
        assert exc_info.value.code == "email_not_configured"
        assert _daily_quota_count(session) == 0
        assert session.scalar(select(func.count()).select_from(RateLimit)) == 0


def test_scan_enqueues_email_dispatch_only_when_enabled_after_final_page(
    session_factory: sessionmaker[ORMSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _context() -> JobContext:
        return JobContext(
            job_id=uuid4(),
            type="reminder_scan",
            payload={},
            user_id=None,
            opportunity_id=None,
            attempt=1,
            max_attempts=5,
        )

    with session_factory() as session:
        _seed(session)
        session.commit()
        monkeypatch.setattr(reminders_module, "get_settings", lambda: Settings())
        handle_reminder_scan(session, _context())
        session.commit()
        jobs = list(session.scalars(select(Job)).all())
        assert jobs == []

    with session_factory() as session:
        monkeypatch.setattr(
            reminders_module,
            "get_settings",
            lambda: _enabled_settings(),
        )
        handle_reminder_scan(session, _context())
        session.commit()
        jobs = list(session.scalars(select(Job)).all())
        assert [job.type for job in jobs] == ["email_dispatch"]
        assert jobs[0].payload["cycle"].startswith("email_dispatch:")
