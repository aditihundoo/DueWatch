"""Integration test verifying `/api/v1/ready` against a real Postgres database."""

import os

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.db.session import get_engine, wait_for_database_ready
from app.main import create_app


@pytest.mark.integration
def test_ready_endpoint_connects_to_postgres(monkeypatch: pytest.MonkeyPatch) -> None:
    db_url = os.getenv("TEST_DATABASE_URL") or os.getenv("DATABASE_URL")
    if not db_url:
        if os.getenv("REQUIRE_POSTGRES") == "1":
            pytest.fail(
                "REQUIRE_POSTGRES=1 is set, but neither TEST_DATABASE_URL "
                "nor DATABASE_URL is configured."
            )
        pytest.skip("TEST_DATABASE_URL / DATABASE_URL not set; run with Postgres in Docker/CI.")

    monkeypatch.setenv("DATABASE_URL", db_url)
    get_settings.cache_clear()
    get_engine.cache_clear()

    wait_for_database_ready()

    client = TestClient(create_app())
    response = client.get("/api/v1/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "db": "ok"}
