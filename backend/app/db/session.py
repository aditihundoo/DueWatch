"""Lazy SQLAlchemy engine creation so `/api/v1/health` never touches or wakes Postgres."""

import logging
import time
from collections.abc import Callable
from functools import lru_cache

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings

logger = logging.getLogger(__name__)

# Transaction-scoped advisory lock held while Alembic runs migrations. It works
# through Neon's transaction-pooled connections and releases automatically on
# commit or rollback, so two containers starting together cannot race.
MIGRATION_ADVISORY_LOCK_KEY = 0x6475657761746368  # ASCII "duewatch"


class StartupDatabaseError(RuntimeError):
    """Raised when the database does not become reachable during startup."""


def database_connect_args(settings: Settings) -> dict[str, int]:
    """Bound every connection attempt, including Alembic and startup checks."""
    return {"connect_timeout": settings.startup_db_connect_timeout_seconds}


def _normalize_database_url(url: str) -> str:
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://") :]
    if url.startswith("postgresql://") and "+psycopg" not in url:
        return "postgresql+psycopg://" + url[len("postgresql://") :]
    return url


@lru_cache
def get_engine() -> Engine:
    settings = get_settings()
    if not settings.database_url:
        raise RuntimeError("DATABASE_URL is not configured.")
    return create_engine(
        _normalize_database_url(settings.database_url),
        connect_args=database_connect_args(settings),
        pool_pre_ping=True,
        pool_size=2,
        max_overflow=3,
    )


def get_session_factory() -> sessionmaker[Session]:
    """Create ORM sessions lazily; the engine is not connected until a query runs."""
    return sessionmaker(
        bind=get_engine(),
        autoflush=False,
        expire_on_commit=False,
    )


def check_database_ready() -> None:
    """Run a lightweight connectivity check (`SELECT 1`). Used by readiness/startup only."""
    engine = get_engine()
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))


def wait_for_database_ready(
    *,
    settings: Settings | None = None,
    probe: Callable[[], None] | None = None,
    sleep: Callable[[float], None] | None = None,
) -> None:
    """Wait for Postgres with bounded attempts so a deploy fails clearly, not silently."""
    resolved = settings or get_settings()
    if not resolved.database_url:
        logger.error("startup_database_check_failed error_type=configuration")
        raise StartupDatabaseError("DATABASE_URL is not configured.")

    run_probe = probe or check_database_ready
    wait = sleep or time.sleep
    attempts = resolved.startup_db_max_attempts
    last_error: Exception | None = None

    for attempt in range(1, attempts + 1):
        try:
            run_probe()
        except (RuntimeError, SQLAlchemyError, OSError) as exc:
            last_error = exc
            if attempt >= attempts:
                break
            logger.warning(
                "startup_database_check_retry attempt=%d max_attempts=%d error_type=%s",
                attempt,
                attempts,
                type(exc).__name__,
            )
            delay = resolved.startup_db_retry_delay_seconds
            if delay > 0:
                wait(delay)
        else:
            logger.info("startup_database_check_ready attempt=%d", attempt)
            return

    logger.error(
        "startup_database_check_failed attempts=%d error_type=%s",
        attempts,
        type(last_error).__name__ if last_error else "unknown",
    )
    raise StartupDatabaseError(
        f"Database startup check failed after {attempts} attempts."
    ) from last_error
