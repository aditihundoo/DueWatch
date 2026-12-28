"""Bounded, resumable Postgres job processing for the authenticated hourly tick.

Claims are atomic (`FOR UPDATE SKIP LOCKED` plus lease timestamps) and committed
before a handler runs. Each job outcome is committed separately so progress
survives restarts or Worker timeouts. Fresh locks are never reclaimed, so an
overlapping or retried tick cannot run the same job twice; locks left behind by
a crashed worker are recovered after the lease expires.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, cast
from uuid import UUID, uuid4

from sqlalchemy import func, text, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session as ORMSession
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings, get_settings
from app.db.models import Job, SchedulerRun
from app.db.session import get_session_factory
from app.services.reminders import (
    EMAIL_DISPATCH_JOB_TYPE,
    REMINDER_SCAN_JOB_TYPE,
    enqueue_hourly_reminder_scan,
    handle_email_dispatch,
    handle_reminder_scan,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class JobContext:
    job_id: UUID
    type: str
    payload: Mapping[str, Any]
    user_id: UUID | None
    opportunity_id: UUID | None
    attempt: int
    max_attempts: int


# Job handlers receive a database session they may use for their own work. The
# tick commits the session together with the job's succeeded status on return.
JobHandler = Callable[[ORMSession, JobContext], None]

# Registered job types. Handlers are added by the features that enqueue them.
JOB_HANDLERS: dict[str, JobHandler] = {
    REMINDER_SCAN_JOB_TYPE: handle_reminder_scan,
    EMAIL_DISPATCH_JOB_TYPE: handle_email_dispatch,
}


class UnsupportedJobTypeError(Exception):
    """Raised when a claimed job has no registered handler."""


class JobLeaseLostError(Exception):
    """Raised when a worker no longer owns the claimed job's lease."""


@dataclass(frozen=True)
class TickCounts:
    claimed: int = 0
    succeeded: int = 0
    failed: int = 0
    deferred: int = 0
    remaining: int = 0


@dataclass(frozen=True)
class TickOptions:
    batch_limit: int
    soft_budget_seconds: float
    lease_seconds: int
    retry_base_seconds: int
    retry_max_seconds: int

    @classmethod
    def from_settings(cls, settings: Settings) -> TickOptions:
        return cls(
            batch_limit=settings.tick_batch_limit,
            soft_budget_seconds=settings.tick_soft_budget_seconds,
            lease_seconds=settings.tick_job_lease_seconds,
            retry_base_seconds=settings.tick_retry_base_seconds,
            retry_max_seconds=settings.tick_retry_max_seconds,
        )


@dataclass(frozen=True)
class ClaimedJob:
    id: UUID
    user_id: UUID | None
    opportunity_id: UUID | None
    type: str
    payload: dict[str, Any]
    attempts: int
    max_attempts: int


_CLAIM_JOB_SQL = text(
    """
    UPDATE jobs
    SET status = 'running',
        attempts = attempts + 1,
        locked_at = now(),
        locked_by = :worker_id,
        updated_at = now()
    WHERE id = (
        SELECT id
        FROM jobs
        WHERE status IN ('queued', 'failed')
          AND run_after <= now()
          AND attempts < max_attempts
        ORDER BY run_after ASC, created_at ASC, id ASC
        FOR UPDATE SKIP LOCKED
        LIMIT 1
    )
    RETURNING id, user_id, opportunity_id, type, payload, attempts, max_attempts
    """
).columns(
    Job.id,
    Job.user_id,
    Job.opportunity_id,
    Job.type,
    Job.payload,
    Job.attempts,
    Job.max_attempts,
)

_RECOVER_STALE_SQL = text(
    """
    UPDATE jobs
    SET status = CASE WHEN attempts >= max_attempts THEN 'dead' ELSE 'failed' END,
        last_error = 'stale_lock_recovered',
        run_after = CASE WHEN attempts >= max_attempts THEN run_after ELSE now() END,
        completed_at = CASE WHEN attempts >= max_attempts THEN now() ELSE NULL END,
        locked_at = NULL,
        locked_by = NULL,
        updated_at = now()
    WHERE status = 'running'
      AND (locked_at IS NULL OR locked_at < :stale_before)
    RETURNING id, status
    """
).columns(Job.id, Job.status)

_COUNT_DUE_SQL = text(
    """
    SELECT count(*)
    FROM jobs
    WHERE status IN ('queued', 'failed')
      AND run_after <= now()
      AND attempts < max_attempts
    """
)


def retry_delay_seconds(attempt: int, *, base_seconds: int, max_seconds: int) -> int:
    """Exponential backoff for a failed attempt, capped at ``max_seconds``."""
    if attempt < 1:
        raise ValueError("attempt must be at least 1")
    exponent = min(attempt - 1, 30)
    return int(min(base_seconds * (2**exponent), max_seconds))


def job_error_code(exc: Exception) -> str:
    """Store only a fixed code and exception type, never the message text."""
    if isinstance(exc, UnsupportedJobTypeError):
        return "unsupported_job_type"
    if isinstance(exc, JobLeaseLostError):
        return "job_lease_lost"
    return f"handler_failed:{type(exc).__name__}"


def claim_next_job(session: ORMSession, worker_id: str) -> ClaimedJob | None:
    """Atomically claim one due job, or return ``None`` when none is available.

    The caller owns the transaction and must commit to persist the claim.
    """
    row = session.execute(_CLAIM_JOB_SQL, {"worker_id": worker_id}).mappings().first()
    if row is None:
        return None

    raw_payload = row["payload"]
    if not isinstance(raw_payload, dict):
        raise RuntimeError("Job payload is not a JSON object.")
    return ClaimedJob(
        id=cast(UUID, row["id"]),
        user_id=cast(UUID | None, row["user_id"]),
        opportunity_id=cast(UUID | None, row["opportunity_id"]),
        type=cast(str, row["type"]),
        payload=dict(raw_payload),
        attempts=cast(int, row["attempts"]),
        max_attempts=cast(int, row["max_attempts"]),
    )


def _finalize_run(
    factory: sessionmaker[ORMSession],
    run_id: UUID,
    *,
    status: Literal["succeeded", "failed"],
    error_code: str | None,
    counts: TickCounts,
    started_monotonic: float,
) -> None:
    duration_ms = max(0, int((time.monotonic() - started_monotonic) * 1000))
    with factory() as db:
        db.execute(
            update(SchedulerRun)
            .where(SchedulerRun.id == run_id)
            .values(
                status=status,
                finished_at=func.now(),
                duration_ms=duration_ms,
                claimed=counts.claimed,
                succeeded=counts.succeeded,
                failed=counts.failed,
                deferred=counts.deferred,
                remaining=counts.remaining,
                error_code=error_code,
                updated_at=func.now(),
            )
        )
        db.commit()


def _record_job_failure(
    factory: sessionmaker[ORMSession],
    job: ClaimedJob,
    worker_id: str,
    error_code: str,
    options: TickOptions,
) -> Literal["retry", "failed"]:
    values: dict[str, Any] = {
        "last_error": error_code,
        "locked_at": None,
        "locked_by": None,
        "updated_at": func.now(),
    }
    if job.attempts >= job.max_attempts:
        values.update(status="dead", completed_at=func.now())
        outcome: Literal["retry", "failed"] = "failed"
        logger.warning(
            "scheduler_job_dead job_id=%s job_type=%s error_code=%s attempts=%d",
            job.id,
            job.type,
            error_code,
            job.attempts,
        )
    else:
        delay = retry_delay_seconds(
            job.attempts,
            base_seconds=options.retry_base_seconds,
            max_seconds=options.retry_max_seconds,
        )
        values.update(
            status="failed",
            run_after=datetime.now(UTC) + timedelta(seconds=delay),
        )
        outcome = "retry"

    with factory() as db:
        result = cast(
            CursorResult[Any],
            db.execute(
                update(Job)
                .where(
                    Job.id == job.id,
                    Job.status == "running",
                    Job.locked_by == worker_id,
                )
                .values(**values)
            ),
        )
        if result.rowcount != 1:
            db.rollback()
            logger.warning("scheduler_job_lease_lost job_id=%s", job.id)
            return "failed"
        db.commit()
    return outcome


def _execute_job(
    factory: sessionmaker[ORMSession],
    job: ClaimedJob,
    worker_id: str,
    handlers: Mapping[str, JobHandler],
    options: TickOptions,
) -> Literal["succeeded", "retry", "failed"]:
    handler = handlers.get(job.type)
    if handler is None:
        logger.warning(
            "scheduler_job_failed job_id=%s job_type=%s error_code=unsupported_job_type",
            job.id,
            job.type,
        )
        return _record_job_failure(factory, job, worker_id, "unsupported_job_type", options)

    context = JobContext(
        job_id=job.id,
        type=job.type,
        payload=job.payload,
        user_id=job.user_id,
        opportunity_id=job.opportunity_id,
        attempt=job.attempts,
        max_attempts=job.max_attempts,
    )
    with factory() as db:
        try:
            handler(db, context)
        except Exception as exc:
            db.rollback()
            error_code = job_error_code(exc)
            logger.warning(
                "scheduler_job_failed job_id=%s job_type=%s error_code=%s",
                job.id,
                job.type,
                error_code,
            )
            return _record_job_failure(factory, job, worker_id, error_code, options)

        result = cast(
            CursorResult[Any],
            db.execute(
                update(Job)
                .where(
                    Job.id == job.id,
                    Job.status == "running",
                    Job.locked_by == worker_id,
                )
                .values(
                    status="succeeded",
                    locked_at=None,
                    locked_by=None,
                    last_error=None,
                    completed_at=func.now(),
                    updated_at=func.now(),
                )
            ),
        )
        if result.rowcount != 1:
            db.rollback()
            logger.warning("scheduler_job_lease_lost job_id=%s", job.id)
            return "failed"
        db.commit()
        return "succeeded"


def run_scheduled_tick(
    *,
    handlers: Mapping[str, JobHandler] | None = None,
    settings: Settings | None = None,
    worker_id: str | None = None,
) -> TickCounts:
    """Recover stale locks, claim a bounded batch and process each job.

    Counts reported to the Worker and stored in ``scheduler_runs``:
    - ``claimed``: job attempts claimed in this tick.
    - ``succeeded``: claimed attempts that completed successfully.
    - ``failed``: jobs that ended in the terminal ``dead`` state this tick
      (exhausted retries or exhausted stale-lock attempts).
    - ``deferred``: failed attempts rescheduled with backoff for a later tick.
    - ``remaining``: due jobs left unclaimed after the batch or soft budget.
    """
    resolved_settings = settings or get_settings()
    options = TickOptions.from_settings(resolved_settings)
    resolved_handlers = JOB_HANDLERS if handlers is None else handlers
    worker = worker_id or f"tick-{uuid4().hex}"
    factory = get_session_factory()
    started_monotonic = time.monotonic()
    deadline = started_monotonic + options.soft_budget_seconds

    claimed = 0
    succeeded = 0
    failed = 0
    deferred = 0

    with factory() as db:
        run = SchedulerRun(status="running")
        db.add(run)
        db.commit()
        run_id = run.id

    try:
        if REMINDER_SCAN_JOB_TYPE in resolved_handlers:
            with factory() as db:
                enqueue_hourly_reminder_scan(db, now=datetime.now(UTC))
                db.commit()

        stale_before = datetime.now(UTC) - timedelta(seconds=options.lease_seconds)
        with factory() as db:
            stale_rows = (
                db.execute(_RECOVER_STALE_SQL, {"stale_before": stale_before}).mappings().all()
            )
            db.commit()
        stale_dead = sum(1 for row in stale_rows if row["status"] == "dead")
        stale_retried = len(stale_rows) - stale_dead
        failed += stale_dead
        if stale_rows:
            logger.warning(
                "scheduler_stale_recovered recovered=%d dead=%d",
                stale_retried,
                stale_dead,
            )

        while claimed < options.batch_limit and time.monotonic() < deadline:
            with factory() as db:
                job = claim_next_job(db, worker)
                if job is not None:
                    db.commit()
                else:
                    db.rollback()
            if job is None:
                break

            claimed += 1
            outcome = _execute_job(factory, job, worker, resolved_handlers, options)
            if outcome == "succeeded":
                succeeded += 1
            elif outcome == "retry":
                deferred += 1
            else:
                failed += 1

        with factory() as db:
            remaining = int(db.execute(_COUNT_DUE_SQL).scalar_one())

        counts = TickCounts(
            claimed=claimed,
            succeeded=succeeded,
            failed=failed,
            deferred=deferred,
            remaining=remaining,
        )
        _finalize_run(
            factory,
            run_id,
            status="succeeded",
            error_code=None,
            counts=counts,
            started_monotonic=started_monotonic,
        )
    except Exception as exc:
        logger.error("scheduler_tick_failed error_type=%s", type(exc).__name__)
        partial_counts = TickCounts(
            claimed=claimed,
            succeeded=succeeded,
            failed=failed,
            deferred=deferred,
            remaining=0,
        )
        try:
            _finalize_run(
                factory,
                run_id,
                status="failed",
                error_code="tick_failed",
                counts=partial_counts,
                started_monotonic=started_monotonic,
            )
        except Exception as record_exc:
            logger.error("scheduler_run_record_failed error_type=%s", type(record_exc).__name__)
        raise

    logger.info(
        "scheduler_tick claimed=%d succeeded=%d failed=%d deferred=%d remaining=%d",
        counts.claimed,
        counts.succeeded,
        counts.failed,
        counts.deferred,
        counts.remaining,
    )
    return counts
