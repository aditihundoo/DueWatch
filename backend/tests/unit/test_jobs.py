"""Unit tests for tick configuration and pure job-queue helpers."""

import pytest

from app.core.config import Settings
from app.services.jobs import (
    JOB_HANDLERS,
    JobLeaseLostError,
    TickOptions,
    UnsupportedJobTypeError,
    job_error_code,
    retry_delay_seconds,
)


def test_retry_delay_uses_exponential_backoff_and_cap() -> None:
    assert retry_delay_seconds(1, base_seconds=60, max_seconds=3600) == 60
    assert retry_delay_seconds(2, base_seconds=60, max_seconds=3600) == 120
    assert retry_delay_seconds(3, base_seconds=60, max_seconds=3600) == 240
    assert retry_delay_seconds(7, base_seconds=60, max_seconds=3600) == 3600
    assert retry_delay_seconds(50, base_seconds=60, max_seconds=3600) == 3600
    with pytest.raises(ValueError):
        retry_delay_seconds(0, base_seconds=60, max_seconds=3600)


def test_job_error_code_never_includes_exception_message() -> None:
    exc = RuntimeError("secret https://private.example/path?token=abc")
    code = job_error_code(exc)

    assert code == "handler_failed:RuntimeError"
    assert "secret" not in code
    assert "private.example" not in code


def test_job_error_code_maps_queue_errors() -> None:
    assert job_error_code(UnsupportedJobTypeError("internal detail")) == "unsupported_job_type"
    assert job_error_code(JobLeaseLostError("internal detail")) == "job_lease_lost"


def test_tick_options_from_settings() -> None:
    settings = Settings(
        tick_batch_limit=7,
        tick_soft_budget_seconds=40.5,
        tick_job_lease_seconds=240,
        tick_retry_base_seconds=30,
        tick_retry_max_seconds=900,
    )

    options = TickOptions.from_settings(settings)

    assert options == TickOptions(
        batch_limit=7,
        soft_budget_seconds=40.5,
        lease_seconds=240,
        retry_base_seconds=30,
        retry_max_seconds=900,
    )


def test_tick_timing_settings_validate_bounds_and_relationships() -> None:
    with pytest.raises(ValueError):
        Settings(tick_batch_limit=0)
    with pytest.raises(ValueError):
        Settings(tick_soft_budget_seconds=0)
    with pytest.raises(ValueError, match="TICK_JOB_LEASE_SECONDS"):
        Settings(tick_job_lease_seconds=60, tick_soft_budget_seconds=60)
    with pytest.raises(ValueError, match="TICK_RETRY_MAX_SECONDS"):
        Settings(tick_retry_base_seconds=120, tick_retry_max_seconds=60)

    valid = Settings()
    assert valid.tick_batch_limit == 20
    assert valid.tick_soft_budget_seconds == 45.0
    assert valid.tick_job_lease_seconds == 300
    assert valid.tick_job_lease_seconds > valid.tick_soft_budget_seconds


def test_email_dispatch_handler_is_registered() -> None:
    from app.services.reminders import EMAIL_DISPATCH_JOB_TYPE, handle_email_dispatch

    assert JOB_HANDLERS[EMAIL_DISPATCH_JOB_TYPE] is handle_email_dispatch
