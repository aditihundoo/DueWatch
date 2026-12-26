"""Authenticated internal scheduler endpoint called by the Cloudflare Worker Cron Trigger."""

import hmac
import logging

from fastapi import APIRouter, Header
from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError

from app.api.errors import AppError
from app.core.config import get_settings
from app.services.jobs import run_scheduled_tick

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/internal", tags=["internal"])


class TickResponse(BaseModel):
    claimed: int
    succeeded: int
    failed: int
    deferred: int
    remaining: int


def _verify_scheduler_secret(provided: str | None) -> None:
    settings = get_settings()
    expected = settings.scheduler_secret
    if not expected:
        raise AppError(
            status_code=503,
            code="scheduler_not_configured",
            message="Scheduler endpoint is not configured.",
        )
    if not provided or not hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8")):
        raise AppError(
            status_code=401,
            code="unauthorized",
            message="Invalid scheduler credentials.",
        )


@router.post("/tick", response_model=TickResponse)
def run_tick(
    x_scheduler_secret: str | None = Header(default=None, alias="X-Scheduler-Secret"),
) -> TickResponse:
    """Recover stale locks and process a bounded batch of due jobs."""
    _verify_scheduler_secret(x_scheduler_secret)
    try:
        counts = run_scheduled_tick()
    except (RuntimeError, SQLAlchemyError) as exc:
        logger.error("scheduler_tick_unavailable error_type=%s", type(exc).__name__)
        raise AppError(
            status_code=503,
            code="scheduler_unavailable",
            message="Scheduler tick could not run.",
        ) from exc
    result = TickResponse(
        claimed=counts.claimed,
        succeeded=counts.succeeded,
        failed=counts.failed,
        deferred=counts.deferred,
        remaining=counts.remaining,
    )
    logger.info(
        "scheduler_tick claimed=%d succeeded=%d failed=%d deferred=%d remaining=%d",
        result.claimed,
        result.succeeded,
        result.failed,
        result.deferred,
        result.remaining,
    )
    return result
