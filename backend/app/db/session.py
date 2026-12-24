"""Lazy SQLAlchemy engine creation so `/api/v1/health` never touches or wakes Postgres."""

from functools import lru_cache

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings

# Transaction-scoped advisory lock held while Alembic runs migrations. It works
# through Neon's transaction-pooled connections and releases automatically on
# commit or rollback, so two containers starting together cannot race.
MIGRATION_ADVISORY_LOCK_KEY = 0x6475657761746368  # ASCII "duewatch"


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
    """Run a lightweight connectivity check (`SELECT 1`). Used only by `/api/v1/ready`."""
    engine = get_engine()
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
