"""Integration tests for the Postgres job queue and hourly tick.

These tests create/truncate tables in an explicit disposable
``TEST_DATABASE_URL`` whose database name contains ``test``.
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session as ORMSession

from alembic import command
from app.core.config import Settings, get_settings
from app.db.session import _normalize_database_url, get_engine, get_session_factory
from app.main import create_app
from app.services import jobs as jobs_module
from app.services.jobs import (
    JobContext,
    TickCounts,
    claim_next_job,
    run_scheduled_tick,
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


def _disposable_test_database_url() -> str:
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        if os.getenv("REQUIRE_POSTGRES") == "1":
            pytest.fail(
                "REQUIRE_POSTGRES=1 is set, but TEST_DATABASE_URL is not configured "
                "for job queue integration tests."
            )
        pytest.skip("TEST_DATABASE_URL not set; run with disposable Postgres in Docker/CI.")

    database_name = (make_url(_normalize_database_url(url)).database or "").lower()
    if "test" not in database_name:
        pytest.fail(
            "Refusing job queue integration tests: TEST_DATABASE_URL must point to a "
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
def tick_env(database_url: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("ENV", "test")
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("SCHEDULER_SECRET", "integration-scheduler-secret")
    monkeypatch.setenv("TICK_BATCH_LIMIT", "20")
    monkeypatch.setenv("TICK_SOFT_BUDGET_SECONDS", "30")
    monkeypatch.setenv("TICK_JOB_LEASE_SECONDS", "300")
    monkeypatch.setenv("TICK_RETRY_BASE_SECONDS", "60")
    monkeypatch.setenv("TICK_RETRY_MAX_SECONDS", "3600")
    get_settings.cache_clear()
    get_engine.cache_clear()
    yield
    get_engine.cache_clear()
    get_settings.cache_clear()


def _insert_job(
    engine: Engine,
    *,
    job_type: str = "test_job",
    status: str = "queued",
    attempts: int = 0,
    max_attempts: int = 3,
    run_after_offset_seconds: int = -60,
    locked_at_offset_seconds: int | None = None,
    locked_by: str | None = None,
    payload: dict[str, Any] | None = None,
) -> UUID:
    now = datetime.now(UTC)
    run_after = now + timedelta(seconds=run_after_offset_seconds)
    locked_at = (
        None
        if locked_at_offset_seconds is None
        else now + timedelta(seconds=locked_at_offset_seconds)
    )
    with engine.begin() as connection:
        job_id = connection.execute(
            text(
                """
                INSERT INTO jobs (
                    type, payload, status, attempts, max_attempts,
                    run_after, locked_at, locked_by
                ) VALUES (
                    :type, CAST(:payload AS jsonb), :status, :attempts, :max_attempts,
                    :run_after, :locked_at, :locked_by
                )
                RETURNING id
                """
            ),
            {
                "type": job_type,
                "payload": json.dumps(payload or {}),
                "status": status,
                "attempts": attempts,
                "max_attempts": max_attempts,
                "run_after": run_after,
                "locked_at": locked_at,
                "locked_by": locked_by,
            },
        ).scalar_one()
    return job_id


def _fetch_job(engine: Engine, job_id: UUID) -> dict[str, Any]:
    with engine.connect() as connection:
        row = (
            connection.execute(
                text(
                    """
                    SELECT status, attempts, max_attempts, run_after, locked_at,
                           locked_by, last_error, completed_at
                    FROM jobs
                    WHERE id = :job_id
                    """
                ),
                {"job_id": job_id},
            )
            .mappings()
            .one()
        )
    return dict(row)


def _scheduler_runs(engine: Engine) -> list[dict[str, Any]]:
    with engine.connect() as connection:
        rows = (
            connection.execute(
                text(
                    """
                    SELECT status, duration_ms, claimed, succeeded, failed,
                           deferred, remaining, error_code, finished_at
                    FROM scheduler_runs
                    ORDER BY started_at ASC, id ASC
                    """
                )
            )
            .mappings()
            .all()
        )
    return [dict(row) for row in rows]


def test_concurrent_claims_never_duplicate_a_job(engine: Engine, tick_env: None) -> None:
    job_ids = [_insert_job(engine, payload={"index": index}) for index in range(8)]
    factory = get_session_factory()
    barrier = threading.Barrier(2)
    claimed_by_worker: dict[str, list[UUID]] = {"worker-a": [], "worker-b": []}
    record_lock = threading.Lock()
    errors: list[BaseException] = []

    def claim_all(worker_id: str) -> None:
        try:
            barrier.wait(timeout=5)
            while True:
                with factory() as db:
                    job = claim_next_job(db, worker_id)
                    if job is not None:
                        db.commit()
                    else:
                        db.rollback()
                if job is None:
                    break
                with record_lock:
                    claimed_by_worker[worker_id].append(job.id)
                time.sleep(0.01)
        except BaseException as exc:
            errors.append(exc)

    threads = [
        threading.Thread(target=claim_all, args=(worker_id,)) for worker_id in claimed_by_worker
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=15)

    assert all(not thread.is_alive() for thread in threads)
    assert errors == []
    combined = claimed_by_worker["worker-a"] + claimed_by_worker["worker-b"]
    assert len(combined) == len(job_ids)
    assert sorted(combined) == sorted(job_ids)
    assert len(set(combined)) == len(job_ids)
    assert sum(len(ids) for ids in claimed_by_worker.values()) == len(job_ids)

    with engine.connect() as connection:
        rows = (
            connection.execute(text("SELECT status, attempts, locked_by, locked_at FROM jobs"))
            .mappings()
            .all()
        )
    assert len(rows) == len(job_ids)
    for row in rows:
        assert row["status"] == "running"
        assert row["attempts"] == 1
        assert row["locked_by"] in {"worker-a", "worker-b"}
        assert row["locked_at"] is not None


def test_overlapping_ticks_run_each_job_once(engine: Engine, tick_env: None) -> None:
    job_ids = [_insert_job(engine, payload={"index": index}) for index in range(4)]
    executed: list[UUID] = []
    record_lock = threading.Lock()
    barrier = threading.Barrier(2)
    results: list[TickCounts] = []
    errors: list[BaseException] = []

    def handler(db: ORMSession, context: JobContext) -> None:
        assert context.payload["index"] >= 0
        db.execute(text("SELECT 1"))
        with record_lock:
            executed.append(context.job_id)
        time.sleep(0.05)

    handlers = {"test_job": handler}

    def run_one(worker_id: str) -> None:
        try:
            barrier.wait(timeout=5)
            result = run_scheduled_tick(handlers=handlers, worker_id=worker_id)
            with record_lock:
                results.append(result)
        except BaseException as exc:
            errors.append(exc)

    threads = [
        threading.Thread(target=run_one, args=("tick-a",)),
        threading.Thread(target=run_one, args=("tick-b",)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)

    assert all(not thread.is_alive() for thread in threads)
    assert errors == []
    assert len(executed) == len(job_ids)
    assert sorted(executed) == sorted(job_ids)
    assert len(set(executed)) == len(job_ids)

    assert len(results) == 2
    assert sum(result.claimed for result in results) == len(job_ids)
    assert sum(result.succeeded for result in results) == len(job_ids)
    assert sum(result.failed for result in results) == 0
    assert sum(result.deferred for result in results) == 0
    assert sum(result.remaining for result in results) == 0

    for job_id in job_ids:
        row = _fetch_job(engine, job_id)
        assert row["status"] == "succeeded"
        assert row["attempts"] == 1
        assert row["locked_at"] is None
        assert row["locked_by"] is None
        assert row["last_error"] is None
        assert row["completed_at"] is not None

    runs = _scheduler_runs(engine)
    assert len(runs) == 2
    assert all(run["status"] == "succeeded" for run in runs)
    assert all(run["duration_ms"] >= 0 for run in runs)
    assert all(run["finished_at"] is not None for run in runs)
    assert sum(run["claimed"] for run in runs) == len(job_ids)
    assert sum(run["succeeded"] for run in runs) == len(job_ids)


def test_stale_lock_recovery_retries_or_marks_dead(engine: Engine, tick_env: None) -> None:
    stale_retryable = _insert_job(
        engine,
        status="running",
        attempts=1,
        max_attempts=3,
        locked_at_offset_seconds=-600,
        locked_by="crashed-worker",
    )
    stale_exhausted = _insert_job(
        engine,
        status="running",
        attempts=1,
        max_attempts=1,
        locked_at_offset_seconds=-600,
        locked_by="crashed-worker",
    )
    fresh_running = _insert_job(
        engine,
        status="running",
        attempts=1,
        max_attempts=3,
        locked_at_offset_seconds=-10,
        locked_by="active-worker",
    )
    executed: list[UUID] = []

    def handler(_db: ORMSession, context: JobContext) -> None:
        executed.append(context.job_id)

    counts = run_scheduled_tick(handlers={"test_job": handler}, worker_id="tick-recovery")

    assert counts == TickCounts(claimed=1, succeeded=1, failed=1, deferred=0, remaining=0)
    assert executed == [stale_retryable]

    recovered = _fetch_job(engine, stale_retryable)
    assert recovered["status"] == "succeeded"
    assert recovered["attempts"] == 2
    assert recovered["locked_at"] is None
    assert recovered["locked_by"] is None
    assert recovered["last_error"] is None
    assert recovered["completed_at"] is not None

    dead = _fetch_job(engine, stale_exhausted)
    assert dead["status"] == "dead"
    assert dead["attempts"] == 1
    assert dead["locked_at"] is None
    assert dead["locked_by"] is None
    assert dead["last_error"] == "stale_lock_recovered"
    assert dead["completed_at"] is not None

    untouched = _fetch_job(engine, fresh_running)
    assert untouched["status"] == "running"
    assert untouched["attempts"] == 1
    assert untouched["locked_by"] == "active-worker"
    assert untouched["locked_at"] is not None

    runs = _scheduler_runs(engine)
    assert len(runs) == 1
    assert runs[0]["status"] == "succeeded"
    assert runs[0]["claimed"] == 1
    assert runs[0]["succeeded"] == 1
    assert runs[0]["failed"] == 1


def test_failed_job_backs_off_then_becomes_dead_without_leaking_message(
    engine: Engine, tick_env: None, caplog: pytest.LogCaptureFixture
) -> None:
    job_id = _insert_job(engine, job_type="failing_job", max_attempts=2)
    attempts = 0

    def failing_handler(_db: ORMSession, _context: JobContext) -> None:
        nonlocal attempts
        attempts += 1
        raise RuntimeError("secret https://private.example/path?token=abc")

    caplog.set_level("INFO")
    first = run_scheduled_tick(handlers={"failing_job": failing_handler}, worker_id="tick-failure")
    assert first == TickCounts(claimed=1, succeeded=0, failed=0, deferred=1, remaining=0)
    assert attempts == 1

    row = _fetch_job(engine, job_id)
    assert row["status"] == "failed"
    assert row["attempts"] == 1
    assert row["locked_at"] is None
    assert row["locked_by"] is None
    assert row["last_error"] == "handler_failed:RuntimeError"
    assert row["completed_at"] is None
    assert row["run_after"] > datetime.now(UTC) + timedelta(seconds=30)

    second = run_scheduled_tick(
        handlers={"failing_job": failing_handler}, worker_id="tick-too-soon"
    )
    assert second == TickCounts(claimed=0, succeeded=0, failed=0, deferred=0, remaining=0)
    assert attempts == 1
    row = _fetch_job(engine, job_id)
    assert row["status"] == "failed"
    assert row["attempts"] == 1

    with engine.begin() as connection:
        connection.execute(
            text("UPDATE jobs SET run_after = now() - interval '1 minute' WHERE id = :job_id"),
            {"job_id": job_id},
        )

    third = run_scheduled_tick(handlers={"failing_job": failing_handler}, worker_id="tick-final")
    assert third == TickCounts(claimed=1, succeeded=0, failed=1, deferred=0, remaining=0)
    assert attempts == 2
    dead = _fetch_job(engine, job_id)
    assert dead["status"] == "dead"
    assert dead["attempts"] == 2
    assert dead["locked_at"] is None
    assert dead["locked_by"] is None
    assert dead["last_error"] == "handler_failed:RuntimeError"
    assert dead["completed_at"] is not None

    assert "private.example" not in caplog.text
    assert "token=abc" not in caplog.text

    runs = _scheduler_runs(engine)
    assert len(runs) == 3
    assert all(run["status"] == "succeeded" for run in runs)
    assert [(run["claimed"], run["deferred"], run["failed"]) for run in runs] == [
        (1, 1, 0),
        (0, 0, 0),
        (1, 0, 1),
    ]


def test_tick_respects_batch_limit_and_reports_remaining(engine: Engine, tick_env: None) -> None:
    job_ids = [_insert_job(engine) for _ in range(2)]
    seen: list[UUID] = []

    def handler(_db: ORMSession, context: JobContext) -> None:
        seen.append(context.job_id)

    settings = Settings(
        database_url=os.environ["DATABASE_URL"],
        tick_batch_limit=1,
        tick_soft_budget_seconds=30,
        tick_job_lease_seconds=300,
    )
    first = run_scheduled_tick(
        handlers={"test_job": handler}, settings=settings, worker_id="tick-cap-1"
    )
    assert first == TickCounts(claimed=1, succeeded=1, failed=0, deferred=0, remaining=1)
    assert len(seen) == 1

    second = run_scheduled_tick(
        handlers={"test_job": handler}, settings=settings, worker_id="tick-cap-2"
    )
    assert second == TickCounts(claimed=1, succeeded=1, failed=0, deferred=0, remaining=0)
    assert sorted(seen) == sorted(job_ids)


def test_unsupported_job_type_fails_visibly(engine: Engine, tick_env: None) -> None:
    job_id = _insert_job(engine, job_type="unknown_job_type", max_attempts=1)

    counts = run_scheduled_tick(handlers={}, worker_id="tick-unsupported")

    assert counts == TickCounts(claimed=1, succeeded=0, failed=1, deferred=0, remaining=0)
    row = _fetch_job(engine, job_id)
    assert row["status"] == "dead"
    assert row["last_error"] == "unsupported_job_type"
    assert row["locked_at"] is None
    assert row["locked_by"] is None


def test_tick_endpoint_processes_jobs_with_postgres(
    engine: Engine,
    tick_env: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    job_id = _insert_job(engine, job_type="endpoint_job")
    seen: list[UUID] = []

    def handler(_db: ORMSession, context: JobContext) -> None:
        seen.append(context.job_id)

    monkeypatch.setitem(jobs_module.JOB_HANDLERS, "endpoint_job", handler)

    with TestClient(create_app()) as client:
        response = client.post(
            "/api/v1/internal/tick",
            headers={"X-Scheduler-Secret": "integration-scheduler-secret"},
        )

    assert response.status_code == 200
    assert response.json() == {
        "claimed": 1,
        "succeeded": 1,
        "failed": 0,
        "deferred": 0,
        "remaining": 0,
    }
    assert seen == [job_id]
    row = _fetch_job(engine, job_id)
    assert row["status"] == "succeeded"
    assert row["attempts"] == 1
    assert row["locked_by"] is None
    assert len(_scheduler_runs(engine)) == 1
