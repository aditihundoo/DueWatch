"""Unit tests for authenticated internal scheduler tick endpoint."""

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings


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
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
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
    assert "test-scheduler-secret" not in caplog.text
