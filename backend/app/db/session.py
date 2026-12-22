"""Lazy SQLAlchemy engine creation so `/api/v1/health` never touches or wakes Postgres."""

from functools import lru_cache

from sqlalchemy import Engine, create_engine, text

from app.core.config import get_settings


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


def check_database_ready() -> None:
    """Run a lightweight connectivity check (`SELECT 1`). Used only by `/api/v1/ready`."""
    engine = get_engine()
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
