"""Unit tests for the bounded startup database wait and timeout wiring."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

import app.main as main_module
from app.cli import wait_for_db as cli_module
from app.core.config import Settings, get_settings
from app.db import session as session_module
from app.db.session import (
    StartupDatabaseError,
    get_engine,
    wait_for_database_ready,
)


def test_wait_for_database_ready_retries_until_neon_wakes() -> None:
    attempts = 0
    sleeps: list[float] = []

    def probe() -> None:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise TimeoutError("simulated connect timeout")

    settings = Settings(
        database_url="postgresql+psycopg://user:pass@example.test:5432/duewatch",
        startup_db_max_attempts=3,
        startup_db_retry_delay_seconds=0.25,
    )
    wait_for_database_ready(settings=settings, probe=probe, sleep=sleeps.append)

    assert attempts == 3
    assert sleeps == [0.25, 0.25]


def test_wait_for_database_ready_fails_clearly_after_max_attempts() -> None:
    attempts = 0
    sleeps: list[float] = []

    def probe() -> None:
        nonlocal attempts
        attempts += 1
        raise OperationalError(
            "SELECT 1",
            {},
            TimeoutError("simulated connection timeout"),
        )

    settings = Settings(
        database_url="postgresql+psycopg://user:topsecret@example.test:5432/duewatch",
        startup_db_max_attempts=3,
        startup_db_retry_delay_seconds=0.5,
    )
    with pytest.raises(StartupDatabaseError, match="after 3 attempts") as exc_info:
        wait_for_database_ready(settings=settings, probe=probe, sleep=sleeps.append)

    assert attempts == 3
    assert sleeps == [0.5, 0.5]
    assert "topsecret" not in str(exc_info.value)


def test_wait_for_database_ready_fails_fast_without_database_url() -> None:
    calls: list[bool] = []
    sleeps: list[float] = []

    with pytest.raises(StartupDatabaseError, match="DATABASE_URL"):
        wait_for_database_ready(
            settings=Settings(database_url="", startup_db_max_attempts=3),
            probe=lambda: calls.append(True),
            sleep=sleeps.append,
        )

    assert calls == []
    assert sleeps == []


def test_engine_uses_configured_connect_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+psycopg://user:pass@example.test:5432/duewatch",
    )
    monkeypatch.setenv("STARTUP_DB_CONNECT_TIMEOUT_SECONDS", "7")
    monkeypatch.setenv("STARTUP_DB_MAX_ATTEMPTS", "4")
    monkeypatch.setenv("STARTUP_DB_RETRY_DELAY_SECONDS", "1.5")
    get_settings.cache_clear()
    get_engine.cache_clear()
    captured: dict[str, object] = {}

    def fake_create_engine(url: str, **kwargs: object) -> object:
        captured["url"] = url
        captured.update(kwargs)
        return object()

    monkeypatch.setattr(session_module, "create_engine", fake_create_engine)
    session_module.get_engine()

    assert captured["url"] == "postgresql+psycopg://user:pass@example.test:5432/duewatch"
    assert captured["connect_args"] == {"connect_timeout": 7}


def test_startup_db_settings_validate_bounds() -> None:
    with pytest.raises(ValueError):
        Settings(startup_db_connect_timeout_seconds=0)
    with pytest.raises(ValueError):
        Settings(startup_db_max_attempts=0)
    with pytest.raises(ValueError):
        Settings(startup_db_retry_delay_seconds=-1)


def test_cli_prints_clear_failure_and_returns_nonzero(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fail(**_kwargs: object) -> None:
        raise StartupDatabaseError("Database startup check failed after 3 attempts.")

    monkeypatch.setattr(cli_module, "wait_for_database_ready", fail)

    assert cli_module.main() == 1
    captured = capsys.readouterr()
    assert "Database startup check failed after 3 attempts." in captured.err


def test_cli_returns_zero_when_database_is_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli_module, "wait_for_database_ready", lambda **_kwargs: None)

    assert cli_module.main() == 0


def test_app_startup_runs_database_wait_outside_test_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+psycopg://user:pass@example.test:5432/duewatch",
    )
    get_settings.cache_clear()
    calls: list[Settings] = []
    monkeypatch.setattr(
        main_module,
        "wait_for_database_ready",
        lambda *, settings: calls.append(settings),
    )
    app = main_module.create_app()

    with TestClient(app) as test_client:
        assert test_client.get("/api/v1/health").status_code == 200

    assert len(calls) == 1


def test_app_startup_fails_when_database_wait_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+psycopg://user:pass@example.test:5432/duewatch",
    )
    get_settings.cache_clear()

    def fail(*, settings: Settings) -> None:
        raise StartupDatabaseError("Database startup check failed after 3 attempts.")

    monkeypatch.setattr(main_module, "wait_for_database_ready", fail)
    app = main_module.create_app()

    with pytest.raises(StartupDatabaseError, match="after 3 attempts"), TestClient(app):
        pass
