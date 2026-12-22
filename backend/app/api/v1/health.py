"""Liveness (`/health`, NO DB query) and readiness (`/ready`, DB check) endpoints."""

import logging
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError

from app.api.errors import AppError
from app.core.config import get_settings
from app.db.session import check_database_ready

logger = logging.getLogger(__name__)

router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    status: Literal["ok"]
    app_name: str
    version: str


class ReadinessResponse(BaseModel):
    status: Literal["ok"]
    db: Literal["ok"]


@router.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    """Render liveness health check. Must NEVER query Postgres."""
    settings = get_settings()
    return HealthResponse(
        status="ok",
        app_name=settings.app_name,
        version=settings.app_version,
    )


@router.get("/ready", response_model=ReadinessResponse)
def ready() -> ReadinessResponse:
    """Database readiness check. Call manually or in deploy smoke checks."""
    try:
        check_database_ready()
    except (RuntimeError, SQLAlchemyError) as exc:
        logger.warning("Readiness check failed error_type=%s", type(exc).__name__)
        raise AppError(
            status_code=503,
            code="database_unavailable",
            message="Database readiness check failed.",
        ) from exc
    return ReadinessResponse(status="ok", db="ok")
