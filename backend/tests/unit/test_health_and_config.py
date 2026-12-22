"""Unit tests for config, error shape, and DB-free health check."""

from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app.api.v1 import health as health_module
from app.core.config import APP_NAME, Settings, get_settings
from app.main import create_app


def test_app_name_constant_is_duewatch() -> None:
    assert APP_NAME == "DueWatch"
    assert get_settings().app_name == APP_NAME


def test_production_refuses_test_auth_bypass() -> None:
    settings = Settings(env="production", enable_test_auth=True)
    with pytest.raises(RuntimeError, match="ENABLE_TEST_AUTH"):
        settings.validate_startup()


def test_health_endpoint_does_not_query_database(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    mock_db_check = MagicMock(side_effect=AssertionError("health must not touch the DB"))
    monkeypatch.setattr(health_module, "check_database_ready", mock_db_check)

    response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "app_name": APP_NAME,
        "version": "0.1.0",
    }
    mock_db_check.assert_not_called()


def test_ready_endpoint_returns_unified_error_when_db_unavailable(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _fail() -> None:
        raise RuntimeError("DATABASE_URL is not configured.")

    monkeypatch.setattr(health_module, "check_database_ready", _fail)

    response = client.get("/api/v1/ready")

    assert response.status_code == 503
    assert response.json() == {
        "code": "database_unavailable",
        "message": "Database readiness check failed.",
        "details": None,
    }


def test_unknown_route_uses_unified_error_shape(client: TestClient) -> None:
    response = client.get("/api/v1/does-not-exist")
    assert response.status_code == 404
    body = response.json()
    assert set(body.keys()) == {"code", "message", "details"}
    assert body["code"] == "http_404"


def test_production_disables_openapi_docs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENV", "production")
    get_settings.cache_clear()
    prod_client = TestClient(create_app())
    assert prod_client.get("/api/docs").status_code == 404
    assert prod_client.get("/api/openapi.json").status_code == 404
