"""Email quota, per-user test-email rate limits and account test email sending."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session as ORMSession

from app.adapters.brevo import (
    BrevoEmailClient,
    BrevoError,
    BrevoNotConfiguredError,
    BrevoOutcomeUnknownError,
    BrevoPermanentError,
    BrevoTemporaryError,
    EmailClient,
    build_brevo_config,
)
from app.core.config import Settings
from app.db.models import RateLimit, User
from app.domain.email import is_valid_email_address, render_test_email

logger = logging.getLogger(__name__)

DAILY_EMAIL_BUCKET = "email_daily"
DAILY_EMAIL_WINDOW_SECONDS = 86400
TEST_EMAIL_RATE_LIMIT = 3
TEST_EMAIL_RATE_WINDOW_SECONDS = 600


class EmailError(Exception):
    """Email service failure mapped to the API's unified error shape."""

    def __init__(
        self,
        *,
        status_code: int,
        code: str,
        message: str,
        details: dict[str, object] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details


def get_email_client(settings: Settings) -> EmailClient:
    """Build the configured Brevo client. Raises when Brevo is not configured."""
    config = build_brevo_config(
        api_key=settings.brevo_api_key,
        sender_email=settings.brevo_sender_email,
        sender_name=settings.brevo_sender_name,
    )
    return BrevoEmailClient(config, timeout_seconds=settings.email_send_timeout_seconds)


def settings_url_from_settings(settings: Settings) -> str | None:
    origins = settings.allowed_origin_list
    return origins[0] if origins else None


def next_utc_day(now: datetime) -> datetime:
    current = now.astimezone(UTC)
    day_start = datetime(current.year, current.month, current.day, tzinfo=UTC)
    return day_start + timedelta(days=1)


def reserve_daily_email_quota(
    db: ORMSession,
    *,
    now: datetime,
    limit: int,
) -> bool:
    """Atomically reserve one slot in today's UTC email quota.

    Returns ``False`` when the daily cap is already reached. The caller owns
    the surrounding transaction so the reservation commits with its dispatch
    claim. This bucket is shared by reminder emails and Settings test emails.
    """
    current = now.astimezone(UTC)
    day_start = datetime(current.year, current.month, current.day, tzinfo=UTC)
    expires_at = day_start + timedelta(days=2)
    statement = (
        pg_insert(RateLimit)
        .values(
            id=uuid4(),
            bucket_key=DAILY_EMAIL_BUCKET,
            window_start=day_start,
            window_seconds=DAILY_EMAIL_WINDOW_SECONDS,
            count=1,
            expires_at=expires_at,
        )
        .on_conflict_do_update(
            constraint="uq_rate_limits_bucket_window",
            set_={
                "count": RateLimit.count + 1,
                "updated_at": func.now(),
                "expires_at": expires_at,
            },
            where=RateLimit.count < limit,
        )
        .returning(RateLimit.count)
    )
    return db.execute(statement).scalar_one_or_none() is not None


def _enforce_test_email_rate_limit(
    db: ORMSession,
    *,
    user_id: UUID,
    now: datetime,
    limit: int = TEST_EMAIL_RATE_LIMIT,
    window_seconds: int = TEST_EMAIL_RATE_WINDOW_SECONDS,
) -> None:
    current = now.astimezone(UTC)
    bucket_key = f"test_email:user:{user_id}"
    epoch = int(current.timestamp())
    window_start = datetime.fromtimestamp(
        (epoch // window_seconds) * window_seconds,
        tz=UTC,
    )
    previous_start = window_start - timedelta(seconds=window_seconds)
    expires_at = window_start + timedelta(seconds=window_seconds * 2)
    try:
        db.execute(delete(RateLimit).where(RateLimit.expires_at < current))
        previous_count = (
            db.scalar(
                select(RateLimit.count).where(
                    RateLimit.bucket_key == bucket_key,
                    RateLimit.window_start == previous_start,
                    RateLimit.window_seconds == window_seconds,
                )
            )
            or 0
        )
        statement = (
            pg_insert(RateLimit)
            .values(
                id=uuid4(),
                bucket_key=bucket_key,
                window_start=window_start,
                window_seconds=window_seconds,
                count=1,
                expires_at=expires_at,
            )
            .on_conflict_do_update(
                constraint="uq_rate_limits_bucket_window",
                set_={
                    "count": RateLimit.count + 1,
                    "updated_at": func.now(),
                    "expires_at": expires_at,
                },
            )
            .returning(RateLimit.count)
        )
        current_count = db.execute(statement).scalar_one()
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise EmailError(
            status_code=503,
            code="email_unavailable",
            message="Email settings are temporarily unavailable. Please try again.",
        ) from exc

    elapsed = max(0.0, min(float(window_seconds), (current - window_start).total_seconds()))
    previous_weight = max(0.0, 1.0 - elapsed / window_seconds)
    if previous_count * previous_weight + current_count > limit:
        raise EmailError(
            status_code=429,
            code="test_email_rate_limited",
            message="Too many test emails. Please wait and try again.",
        )


def send_test_email_for_user(
    db: ORMSession,
    *,
    user: User,
    settings: Settings,
    now: datetime | None = None,
    client: EmailClient | None = None,
) -> None:
    """Send a test email only to the signed-in user's own account address.

    Works regardless of the account email-reminder switch and regardless of
    ``EMAIL_SENDING_ENABLED``. It is per-user rate limited and consumes one
    slot from the shared daily email quota.
    """
    current = (now or datetime.now(UTC)).astimezone(UTC)
    if not is_valid_email_address(user.email):
        raise EmailError(
            status_code=422,
            code="invalid_email_address",
            message="Your account email address cannot receive mail.",
        )
    try:
        resolved_client = client or get_email_client(settings)
    except BrevoNotConfiguredError as exc:
        raise EmailError(
            status_code=503,
            code="email_not_configured",
            message="Email delivery is not configured on this server.",
        ) from exc

    _enforce_test_email_rate_limit(db, user_id=user.id, now=current)
    try:
        reserved = reserve_daily_email_quota(
            db,
            now=current,
            limit=settings.email_daily_limit,
        )
        if not reserved:
            db.commit()
            raise EmailError(
                status_code=429,
                code="email_daily_cap_reached",
                message="The daily email limit has been reached. Please try again after 00:00 UTC.",
            )
        db.commit()
    except EmailError:
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        raise EmailError(
            status_code=503,
            code="email_unavailable",
            message="Email delivery is temporarily unavailable. Please try again.",
        ) from exc

    rendered = render_test_email(
        recipient_name=user.display_name,
        settings_url=settings_url_from_settings(settings),
    )
    try:
        resolved_client.send_email(
            to_email=user.email,
            to_name=user.display_name,
            subject=rendered.subject,
            html_content=rendered.html_content,
            text_content=rendered.text_content,
        )
    except BrevoTemporaryError as exc:
        logger.warning("test_email_temporary_failure error_code=%s", exc.code)
        raise EmailError(
            status_code=503,
            code="email_provider_unavailable",
            message="Email delivery is temporarily unavailable. Please try again later.",
        ) from exc
    except BrevoOutcomeUnknownError as exc:
        logger.warning("test_email_outcome_unknown")
        raise EmailError(
            status_code=504,
            code="send_outcome_unknown",
            message="The email service did not confirm delivery. Please check before retrying.",
        ) from exc
    except BrevoPermanentError as exc:
        logger.warning("test_email_permanent_failure error_code=%s", exc.code)
        raise EmailError(
            status_code=502,
            code="email_send_failed",
            message="The email service rejected the message. Please try again later.",
        ) from exc
    except BrevoError as exc:
        logger.warning("test_email_failure error_type=%s", type(exc).__name__)
        raise EmailError(
            status_code=502,
            code="email_send_failed",
            message="The email service rejected the message. Please try again later.",
        ) from exc
    logger.info("test_email_sent user_id=%s", user.id)
