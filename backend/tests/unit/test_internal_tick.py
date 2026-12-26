"""Unit tests for authenticated internal scheduler tick endpoint."""

import pytest
from fastapi.testclient import TestClient

from app.api.v1 import internal as internal_module
from app.core.config import get_settings
from app.services.jobs import TickCounts


def test_tick_rejects_missing_secret(client: TestClient) -> None:
    response = client.post("/api/v1/internal/tick")
    assert response.status_code == 401
    assert response.json()["code"] == "unauthorized"


def test_tick_rejects_invalid_secret(client: TestClient) -> None:
    response = client.post(
        "/api/v1/internal/tick",
        headers={"X-Scheduler-Secret": "wrong-secret"},
    )
    assert response.status_code == 401
    assert response.json()["code"] == "unauthorized"


def test_tick_fails_closed_when_secret_unconfigured(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SCHEDULER_SECRET", "")
    get_settings.cache_clear()

    response = client.post(
        "/api/v1/internal/tick",
        headers={"X-Scheduler-Secret": "anything"},
    )
    assert response.status_code == 503
    assert response.json()["code"] == "scheduler_not_configured"


def test_tick_returns_aggregate_counts_with_valid_secret(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    calls: list[bool] = []

    def fake_tick() -> TickCounts:
        calls.append(True)
        return TickCounts()

    monkeypatch.setattr(internal_module, "run_scheduled_tick", fake_tick)
    with caplog.at_level("INFO"):
        response = client.post(
            "/api/v1/internal/tick",
            headers={"X-Scheduler-Secret": "test-scheduler-secret"},
        )

    assert response.status_code == 200
    assert response.json() == {
        "claimed": 0,
        "succeeded": 0,
        "failed": 0,
        "deferred": 0,
        "remaining": 0,
    }
    assert calls == [True]
    assert "test-scheduler-secret" not in caplog.text


def test_tick_returns_processing_counts(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        internal_module,
        "run_scheduled_tick",
        lambda: TickCounts(claimed=3, succeeded=2, failed=0, deferred=1, remaining=4),
    )

    response = client.post(
        "/api/v1/internal/tick",
        headers={"X-Scheduler-Secret": "test-scheduler-secret"},
    )

    assert response.status_code == 200
    assert response.json() == {
        "claimed": 3,
        "succeeded": 2,
        "failed": 0,
        "deferred": 1,
        "remaining": 4,
    }


def test_tick_rejects_missing_secret_without_running_jobs(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unexpected_tick() -> TickCounts:
        raise AssertionError("unauthenticated tick must not process jobs")

    monkeypatch.setattr(internal_module, "run_scheduled_tick", unexpected_tick)

    response = client.post("/api/v1/internal/tick")

    assert response.status_code == 401


def test_tick_maps_database_unavailable_to_retryable_503(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail_tick() -> TickCounts:
        raise RuntimeError("DATABASE_URL is not configured.")

    monkeypatch.setattr(internal_module, "run_scheduled_tick", fail_tick)

    response = client.post(
        "/api/v1/internal/tick",
        headers={"X-Scheduler-Secret": "test-scheduler-secret"},
    )

    assert response.status_code == 503
    assert response.json()["code"] == "scheduler_unavailable"
