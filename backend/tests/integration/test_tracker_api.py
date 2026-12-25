"""Integration tests for user-scoped opportunity and deadline CRUD APIs.

These tests write to and truncate tables in an explicit disposable
``TEST_DATABASE_URL`` whose database name contains ``test``. They never fall
back to ``DATABASE_URL``.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse
from uuid import UUID

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url

from alembic import command
from app.adapters.google_oauth import GoogleTokenExchangeError, GoogleTokenValidationError
from app.api.v1.auth import get_google_oauth_adapter
from app.core.config import get_settings
from app.db.session import _normalize_database_url, get_engine
from app.domain.auth import GoogleIdentity, pkce_challenge
from app.main import create_app

pytestmark = pytest.mark.integration

BACKEND_ROOT = Path(__file__).resolve().parents[2]

CLIENT_ID = "integration-client-id.apps.googleusercontent.com"
CLIENT_SECRET = "integration-client-secret"
REDIRECT_URI = "https://duewatch-djm.pages.dev/api/v1/auth/google/callback"
ALLOWED_ORIGIN = "https://duewatch-djm.pages.dev"
BACKEND_URL = "https://duewatch-api.onrender.com"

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
                "for tracker integration tests."
            )
        pytest.skip("TEST_DATABASE_URL not set; run with disposable Postgres in Docker/CI.")

    database_name = (make_url(_normalize_database_url(url)).database or "").lower()
    if "test" not in database_name:
        pytest.fail(
            "Refusing tracker integration tests: TEST_DATABASE_URL must point to a "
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
def auth_env(database_url: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("GOOGLE_CLIENT_ID", CLIENT_ID)
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", CLIENT_SECRET)
    monkeypatch.setenv("GOOGLE_REDIRECT_URI", REDIRECT_URI)
    monkeypatch.delenv("ALLOWED_ORIGINS", raising=False)
    get_settings.cache_clear()
    get_engine.cache_clear()
    yield
    get_engine.cache_clear()
    get_settings.cache_clear()


class FakeGoogleAdapter:
    def __init__(self, identity: GoogleIdentity | None = None) -> None:
        self.identity = identity or GoogleIdentity(
            subject="google-sub-ada",
            email="ada@example.test",
            display_name="Ada Student",
            avatar_url="https://example.test/ada.png",
        )
        self.expected_nonce: str | None = None
        self.expected_challenge: str | None = None

    def authorization_url(self, *, state: str, nonce: str, code_challenge: str) -> str:
        self.expected_nonce = nonce
        self.expected_challenge = code_challenge
        query = urlencode(
            {
                "client_id": CLIENT_ID,
                "redirect_uri": REDIRECT_URI,
                "response_type": "code",
                "scope": "openid email profile",
                "state": state,
                "nonce": nonce,
                "code_challenge": code_challenge,
                "code_challenge_method": "S256",
            }
        )
        return f"https://accounts.google.com/o/oauth2/v2/auth?{query}"

    def exchange_code(self, *, code: str, code_verifier: str) -> str:
        if code == "exchange-error":
            raise GoogleTokenExchangeError("simulated google exchange failure")
        assert self.expected_challenge is not None
        assert pkce_challenge(code_verifier) == self.expected_challenge
        return "fake-google-id-token"

    def verify_id_token(self, id_token: str, *, nonce: str) -> GoogleIdentity:
        if id_token != "fake-google-id-token":
            raise GoogleTokenValidationError("unexpected token")
        assert self.expected_nonce is not None
        assert nonce == self.expected_nonce
        return self.identity


def _client(adapter: FakeGoogleAdapter) -> TestClient:
    app = create_app()
    app.dependency_overrides[get_google_oauth_adapter] = lambda: adapter
    return TestClient(app, base_url=BACKEND_URL)


def _login(client: TestClient, adapter: FakeGoogleAdapter) -> None:
    start = client.get("/api/v1/auth/google/start", follow_redirects=False)
    assert start.status_code == 302
    state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]
    callback = client.get(
        "/api/v1/auth/google/callback",
        params={"code": "google-auth-code", "state": state},
        follow_redirects=False,
    )
    assert callback.status_code == 302
    assert client.cookies.get("duewatch_session")
    assert client.cookies.get("duewatch_csrf")


def _mutation_headers(client: TestClient) -> dict[str, str]:
    csrf_token = client.cookies.get("duewatch_csrf")
    assert csrf_token
    return {"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": csrf_token}


def _assert_error(response: Any, status_code: int, code: str) -> dict[str, Any]:
    assert response.status_code == status_code
    body = response.json()
    assert set(body) == {"code", "message", "details"}
    assert body["code"] == code
    return body  # type: ignore[no-any-return]


def _parse_instant(value: str) -> datetime:
    return datetime.fromisoformat(value).astimezone(UTC)


def test_opportunity_crud_archival_and_cursor_pagination(auth_env: None, engine: Engine) -> None:
    adapter = FakeGoogleAdapter()
    with _client(adapter) as client:
        _login(client, adapter)
        me = client.get("/api/v1/me").json()
        headers = _mutation_headers(client)

        create = client.post(
            "/api/v1/opportunities",
            headers=headers,
            json={
                "title": "  MSc Data Science  ",
                "organisation": "  Example University  ",
                "type": "Masters",
                "status": "preparing",
                "tags": ["  priority  ", "priority", "eu"],
                "notes": "Transcript needed",
                "source_url": "https://example.test/apply",
            },
        )
        assert create.status_code == 201
        assert create.headers["cache-control"] == "no-store"
        created = create.json()
        opportunity_id = UUID(created["id"])
        assert created["title"] == "MSc Data Science"
        assert created["organisation"] == "Example University"
        assert created["type"] == "Masters"
        assert created["status"] == "preparing"
        assert created["tags"] == ["priority", "eu"]
        assert created["notes"] == "Transcript needed"
        assert created["source_url"] == "https://example.test/apply"
        assert created["archived_at"] is None

        other_ids: list[str] = []
        for title in ("Scholarship", "Internship"):
            response = client.post("/api/v1/opportunities", headers=headers, json={"title": title})
            assert response.status_code == 201
            other_ids.append(response.json()["id"])

        first_page = client.get("/api/v1/opportunities", params={"limit": 2})
        assert first_page.status_code == 200
        assert first_page.headers["cache-control"] == "no-store"
        first_body = first_page.json()
        assert len(first_body["items"]) == 2
        assert first_body["next_cursor"]

        second_page = client.get(
            "/api/v1/opportunities",
            params={"limit": 2, "cursor": first_body["next_cursor"]},
        )
        assert second_page.status_code == 200
        second_body = second_page.json()
        assert len(second_body["items"]) == 1
        assert second_body["next_cursor"] is None

        all_ids = {item["id"] for item in first_body["items"]}
        all_ids.update(item["id"] for item in second_body["items"])
        assert all_ids == {created["id"], *other_ids}

        patch = client.patch(
            f"/api/v1/opportunities/{opportunity_id}",
            headers=headers,
            json={
                "title": "MSc Advanced Data Science",
                "status": "submitted",
                "tags": ["done", "done"],
                "notes": None,
            },
        )
        assert patch.status_code == 200
        updated = patch.json()
        assert updated["title"] == "MSc Advanced Data Science"
        assert updated["status"] == "submitted"
        assert updated["tags"] == ["done"]
        assert updated["notes"] is None
        assert updated["organisation"] == "Example University"

        archive = client.delete(f"/api/v1/opportunities/{opportunity_id}", headers=headers)
        assert archive.status_code == 200
        archived = archive.json()
        assert archived["archived_at"] is not None

        hidden = client.get("/api/v1/opportunities").json()
        assert str(opportunity_id) not in {item["id"] for item in hidden["items"]}
        assert len(hidden["items"]) == 2

        with_archived = client.get(
            "/api/v1/opportunities", params={"include_archived": "true"}
        ).json()
        assert str(opportunity_id) in {item["id"] for item in with_archived["items"]}
        assert len(with_archived["items"]) == 3

        fetched_archived = client.get(f"/api/v1/opportunities/{opportunity_id}")
        assert fetched_archived.status_code == 200
        assert fetched_archived.json()["archived_at"] == archived["archived_at"]

        archive_again = client.delete(f"/api/v1/opportunities/{opportunity_id}", headers=headers)
        assert archive_again.status_code == 200
        assert archive_again.json()["archived_at"] == archived["archived_at"]

    with engine.connect() as connection:
        rows = (
            connection.execute(text("SELECT id, user_id, title, archived_at FROM opportunities"))
            .mappings()
            .all()
        )
    assert len(rows) == 3
    assert all(str(row["user_id"]) == me["id"] for row in rows)
    stored = next(row for row in rows if row["id"] == opportunity_id)
    assert stored["title"] == "MSc Advanced Data Science"
    assert stored["archived_at"] is not None


def test_deadline_crud_date_only_aoe_and_dst_rules(auth_env: None, engine: Engine) -> None:
    adapter = FakeGoogleAdapter()
    with _client(adapter) as client:
        _login(client, adapter)
        me = client.get("/api/v1/me").json()
        headers = _mutation_headers(client)

        opportunity = client.post(
            "/api/v1/opportunities",
            headers=headers,
            json={"title": "MSc Data Science"},
        )
        assert opportunity.status_code == 201
        opportunity_id = opportunity.json()["id"]
        deadlines_url = f"/api/v1/opportunities/{opportunity_id}/deadlines"

        london = client.post(
            deadlines_url,
            headers=headers,
            json={
                "kind": "final",
                "local_year": 2031,
                "local_month": 12,
                "local_day": 27,
                "local_time": "12:30:00",
                "time_zone": "Europe/London",
                "state": "confirmed",
                "source_snippet": "Deadline: 27 Dec at 12:30",
            },
        )
        assert london.status_code == 201
        assert london.headers["cache-control"] == "no-store"
        london_body = london.json()
        london_id = london_body["id"]
        assert _parse_instant(london_body["utc_instant"]) == datetime(
            2031, 12, 27, 12, 30, tzinfo=UTC
        )
        assert london_body["requires_time_zone_confirmation"] is False
        assert london_body["local_time"].startswith("12:30:00")

        aoe = client.post(
            deadlines_url,
            headers=headers,
            json={
                "kind": "final",
                "local_year": 2031,
                "local_month": 12,
                "local_day": 27,
                "time_zone": "Etc/GMT+12",
                "state": "confirmed",
            },
        )
        assert aoe.status_code == 201
        aoe_body = aoe.json()
        # Etc/GMT+12 is UTC-12: 2031-12-27 00:00 local + 12h = 2031-12-27 12:00Z.
        assert _parse_instant(aoe_body["utc_instant"]) == datetime(2031, 12, 27, 12, 0, tzinfo=UTC)
        assert aoe_body["local_time"] is None
        assert aoe_body["requires_time_zone_confirmation"] is True

        suggested = client.post(
            deadlines_url,
            headers=headers,
            json={
                "kind": "final",
                "local_month": 12,
                "local_day": 27,
                "time_zone": "Europe/London",
            },
        )
        assert suggested.status_code == 201
        suggested_body = suggested.json()
        suggested_id = suggested_body["id"]
        assert suggested_body["state"] == "suggested"
        assert suggested_body["local_year"] is None
        assert suggested_body["utc_instant"] is None

        first_page = client.get(deadlines_url, params={"limit": 2})
        assert first_page.status_code == 200
        first_body = first_page.json()
        assert len(first_body["items"]) == 2
        assert first_body["next_cursor"]
        second_page = client.get(
            deadlines_url,
            params={"limit": 2, "cursor": first_body["next_cursor"]},
        )
        assert second_page.status_code == 200
        second_body = second_page.json()
        assert len(second_body["items"]) == 1
        assert second_body["next_cursor"] is None
        assert {item["id"] for item in [*first_body["items"], *second_body["items"]]} == {
            london_id,
            aoe_body["id"],
            suggested_id,
        }

        update = client.patch(
            f"/api/v1/deadlines/{london_id}",
            headers=headers,
            json={"source_snippet": "Updated quote", "local_time": "18:00:00"},
        )
        assert update.status_code == 200
        updated = update.json()
        assert updated["source_snippet"] == "Updated quote"
        assert _parse_instant(updated["utc_instant"]) == datetime(2031, 12, 27, 18, 0, tzinfo=UTC)

        confirm_incomplete = client.patch(
            f"/api/v1/deadlines/{suggested_id}",
            headers=headers,
            json={"state": "confirmed"},
        )
        incomplete_body = _assert_error(confirm_incomplete, 422, "deadline_confirmation_incomplete")
        assert incomplete_body["details"] == {"field": "local_year"}
        still_suggested = client.get(deadlines_url).json()
        assert (
            next(item for item in still_suggested["items"] if item["id"] == suggested_id)["state"]
            == "suggested"
        )

        deleted = client.delete(f"/api/v1/deadlines/{suggested_id}", headers=headers)
        assert deleted.status_code == 204
        assert deleted.headers["cache-control"] == "no-store"
        assert (
            client.delete(f"/api/v1/deadlines/{suggested_id}", headers=headers).status_code == 404
        )

        nonexistent = client.post(
            deadlines_url,
            headers=headers,
            json={
                "kind": "final",
                "local_year": 2024,
                "local_month": 3,
                "local_day": 10,
                "local_time": "02:30:00",
                "time_zone": "America/New_York",
                "state": "confirmed",
            },
        )
        nonexistent_body = _assert_error(nonexistent, 422, "deadline_time_nonexistent")
        assert nonexistent_body["details"] == {"field": "local_time"}

        ambiguous_payload = {
            "kind": "final",
            "local_year": 2024,
            "local_month": 11,
            "local_day": 3,
            "local_time": "01:30:00",
            "time_zone": "America/New_York",
            "state": "confirmed",
        }
        ambiguous = client.post(deadlines_url, headers=headers, json=ambiguous_payload)
        ambiguous_body = _assert_error(ambiguous, 422, "deadline_time_ambiguous")
        assert ambiguous_body["details"] == {"field": "time_disambiguation"}

        earlier = client.post(
            deadlines_url,
            headers=headers,
            json={**ambiguous_payload, "time_disambiguation": "earlier"},
        )
        assert earlier.status_code == 201
        earlier_body = earlier.json()
        assert _parse_instant(earlier_body["utc_instant"]) == datetime(
            2024, 11, 3, 5, 30, tzinfo=UTC
        )

        preserved = client.patch(
            f"/api/v1/deadlines/{earlier_body['id']}",
            headers=headers,
            json={"source_snippet": "No fold change"},
        )
        assert preserved.status_code == 200
        assert _parse_instant(preserved.json()["utc_instant"]) == datetime(
            2024, 11, 3, 5, 30, tzinfo=UTC
        )

        switched = client.patch(
            f"/api/v1/deadlines/{earlier_body['id']}",
            headers=headers,
            json={"time_disambiguation": "later"},
        )
        assert switched.status_code == 200
        assert _parse_instant(switched.json()["utc_instant"]) == datetime(
            2024, 11, 3, 6, 30, tzinfo=UTC
        )

        later = client.post(
            deadlines_url,
            headers=headers,
            json={**ambiguous_payload, "time_disambiguation": "later"},
        )
        assert later.status_code == 201
        assert _parse_instant(later.json()["utc_instant"]) == datetime(
            2024, 11, 3, 6, 30, tzinfo=UTC
        )

        incomplete = client.post(
            deadlines_url,
            headers=headers,
            json={
                "kind": "final",
                "local_month": 12,
                "local_day": 27,
                "state": "confirmed",
            },
        )
        incomplete_body = _assert_error(incomplete, 422, "deadline_confirmation_incomplete")
        assert incomplete_body["details"] == {"field": "local_year"}

        invalid_zone = client.post(
            deadlines_url,
            headers=headers,
            json={
                "kind": "final",
                "local_year": 2031,
                "local_month": 12,
                "local_day": 27,
                "time_zone": "Mars/Olympus",
            },
        )
        _assert_error(invalid_zone, 422, "invalid_time_zone")

        invalid_date = client.post(
            deadlines_url,
            headers=headers,
            json={
                "kind": "final",
                "local_year": 2025,
                "local_month": 2,
                "local_day": 29,
            },
        )
        _assert_error(invalid_date, 422, "invalid_calendar_date")

    with engine.connect() as connection:
        rows = connection.execute(text("SELECT user_id FROM deadlines")).mappings().all()
    assert len(rows) == 4
    assert all(str(row["user_id"]) == me["id"] for row in rows)


def test_cross_user_access_returns_404_and_ownership_fields_are_rejected(
    auth_env: None, engine: Engine
) -> None:
    adapter_a = FakeGoogleAdapter()
    adapter_b = FakeGoogleAdapter(
        GoogleIdentity(
            subject="google-sub-grace",
            email="grace@example.test",
            display_name="Grace Student",
            avatar_url=None,
        )
    )
    with _client(adapter_a) as client_a, _client(adapter_b) as client_b:
        _login(client_a, adapter_a)
        _login(client_b, adapter_b)
        headers_a = _mutation_headers(client_a)
        headers_b = _mutation_headers(client_b)
        me_a = client_a.get("/api/v1/me").json()
        me_b = client_b.get("/api/v1/me").json()

        opportunity = client_a.post(
            "/api/v1/opportunities",
            headers=headers_a,
            json={"title": "Ada's Programme"},
        )
        assert opportunity.status_code == 201
        opportunity_id = opportunity.json()["id"]
        deadlines_url = f"/api/v1/opportunities/{opportunity_id}/deadlines"

        deadline = client_a.post(
            deadlines_url,
            headers=headers_a,
            json={
                "kind": "final",
                "local_year": 2031,
                "local_month": 12,
                "local_day": 27,
                "time_zone": "Europe/London",
                "state": "confirmed",
            },
        )
        assert deadline.status_code == 201
        deadline_id = deadline.json()["id"]

        assert client_b.get("/api/v1/opportunities").json()["items"] == []
        _assert_error(
            client_b.get(f"/api/v1/opportunities/{opportunity_id}"),
            404,
            "opportunity_not_found",
        )
        _assert_error(
            client_b.patch(
                f"/api/v1/opportunities/{opportunity_id}",
                headers=headers_b,
                json={"title": "Hijacked"},
            ),
            404,
            "opportunity_not_found",
        )
        _assert_error(
            client_b.delete(f"/api/v1/opportunities/{opportunity_id}", headers=headers_b),
            404,
            "opportunity_not_found",
        )
        _assert_error(client_b.get(deadlines_url), 404, "opportunity_not_found")
        _assert_error(
            client_b.post(
                deadlines_url,
                headers=headers_b,
                json={
                    "kind": "final",
                    "local_year": 2031,
                    "local_month": 12,
                    "local_day": 27,
                },
            ),
            404,
            "opportunity_not_found",
        )
        _assert_error(
            client_b.patch(
                f"/api/v1/deadlines/{deadline_id}",
                headers=headers_b,
                json={"kind": "early"},
            ),
            404,
            "deadline_not_found",
        )
        _assert_error(
            client_b.delete(f"/api/v1/deadlines/{deadline_id}", headers=headers_b),
            404,
            "deadline_not_found",
        )

        ada_opportunity = client_a.get(f"/api/v1/opportunities/{opportunity_id}")
        assert ada_opportunity.status_code == 200
        assert ada_opportunity.json()["title"] == "Ada's Programme"
        ada_deadlines = client_a.get(deadlines_url)
        assert ada_deadlines.status_code == 200
        assert [item["id"] for item in ada_deadlines.json()["items"]] == [deadline_id]

        grace_opportunity = client_b.post(
            "/api/v1/opportunities",
            headers=headers_b,
            json={"title": "Grace's Programme"},
        )
        assert grace_opportunity.status_code == 201
        assert [
            item["title"] for item in client_b.get("/api/v1/opportunities").json()["items"]
        ] == ["Grace's Programme"]
        assert [
            item["title"] for item in client_a.get("/api/v1/opportunities").json()["items"]
        ] == ["Ada's Programme"]

        _assert_error(
            client_a.post(
                "/api/v1/opportunities",
                headers=headers_a,
                json={"title": "Injected Owner", "user_id": me_b["id"]},
            ),
            422,
            "validation_error",
        )
        _assert_error(
            client_a.post(
                deadlines_url,
                headers=headers_a,
                json={
                    "kind": "final",
                    "local_year": 2031,
                    "local_month": 12,
                    "local_day": 27,
                    "opportunity_id": opportunity_id,
                },
            ),
            422,
            "validation_error",
        )
        _assert_error(
            client_a.patch(
                f"/api/v1/deadlines/{deadline_id}",
                headers=headers_a,
                json={"state": "suggested", "user_id": me_b["id"]},
            ),
            422,
            "validation_error",
        )

    with engine.connect() as connection:
        opportunities = (
            connection.execute(text("SELECT user_id, title FROM opportunities")).mappings().all()
        )
        deadline_owner = (
            connection.execute(text("SELECT user_id, kind, state FROM deadlines")).mappings().one()
        )
    assert len(opportunities) == 2
    owners = {str(row["user_id"]): row["title"] for row in opportunities}
    assert owners == {me_a["id"]: "Ada's Programme", me_b["id"]: "Grace's Programme"}
    assert str(deadline_owner["user_id"]) == me_a["id"]
    assert deadline_owner["kind"] == "final"
    assert deadline_owner["state"] == "confirmed"

    with _client(adapter_a) as unauthenticated:
        _assert_error(unauthenticated.get("/api/v1/opportunities"), 401, "unauthorized")
        _assert_error(
            unauthenticated.post(
                "/api/v1/opportunities",
                headers={"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": "fake"},
                json={"title": "No session"},
            ),
            401,
            "unauthorized",
        )


def test_tracker_mutations_require_origin_and_csrf(auth_env: None, engine: Engine) -> None:
    adapter = FakeGoogleAdapter()
    with _client(adapter) as client:
        _login(client, adapter)
        csrf_token = client.cookies.get("duewatch_csrf")
        assert csrf_token

        missing_origin = client.post(
            "/api/v1/opportunities",
            headers={"X-CSRF-Token": csrf_token},
            json={"title": "Blocked"},
        )
        _assert_error(missing_origin, 403, "invalid_origin")

        bad_origin = client.post(
            "/api/v1/opportunities",
            headers={"Origin": "https://evil.example", "X-CSRF-Token": csrf_token},
            json={"title": "Blocked"},
        )
        _assert_error(bad_origin, 403, "invalid_origin")

        bad_csrf = client.post(
            "/api/v1/opportunities",
            headers={"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": "wrong-token"},
            json={"title": "Blocked"},
        )
        _assert_error(bad_csrf, 403, "csrf_failed")

        assert client.get("/api/v1/opportunities").json()["items"] == []

        created = client.post(
            "/api/v1/opportunities",
            headers=_mutation_headers(client),
            json={"title": "Allowed"},
        )
        assert created.status_code == 201
        opportunity_id = created.json()["id"]
        deadlines_url = f"/api/v1/opportunities/{opportunity_id}/deadlines"

        assert (
            client.post(
                deadlines_url, json={"kind": "final", "local_month": 1, "local_day": 1}
            ).status_code
            == 403
        )
        assert (
            client.patch(
                f"/api/v1/opportunities/{opportunity_id}",
                headers={"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": "wrong-token"},
                json={"title": "Blocked"},
            ).status_code
            == 403
        )
        assert (
            client.delete(
                f"/api/v1/opportunities/{opportunity_id}",
                headers={"Origin": "https://evil.example", "X-CSRF-Token": csrf_token},
            ).status_code
            == 403
        )

        still_there = client.get(f"/api/v1/opportunities/{opportunity_id}").json()
        assert still_there["title"] == "Allowed"
        assert still_there["archived_at"] is None

    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM opportunities")).scalar_one() == 1
        assert connection.execute(text("SELECT count(*) FROM deadlines")).scalar_one() == 0


@pytest.mark.parametrize(
    ("method", "path", "payload", "expected_code"),
    [
        ("post", "/api/v1/opportunities", {"title": "x" * 301}, "validation_error"),
        (
            "post",
            "/api/v1/opportunities",
            {"title": "Valid", "unknown": "field"},
            "validation_error",
        ),
        (
            "post",
            "/api/v1/opportunities",
            {"title": "Valid", "tags": ["x"] * 26},
            "validation_error",
        ),
        (
            "post",
            "/api/v1/opportunities",
            {"title": "Valid", "status": "pending"},
            "validation_error",
        ),
    ],
)
def test_tracker_input_limits_and_unknown_fields(
    auth_env: None,
    method: str,
    path: str,
    payload: dict[str, object],
    expected_code: str,
) -> None:
    adapter = FakeGoogleAdapter()
    with _client(adapter) as client:
        _login(client, adapter)
        response = getattr(client, method)(path, headers=_mutation_headers(client), json=payload)
        _assert_error(response, 422, expected_code)


def test_tracker_list_query_validation(auth_env: None) -> None:
    adapter = FakeGoogleAdapter()
    with _client(adapter) as client:
        _login(client, adapter)
        _assert_error(
            client.get("/api/v1/opportunities", params={"limit": 0}),
            422,
            "validation_error",
        )
        _assert_error(
            client.get("/api/v1/opportunities", params={"cursor": "not-a-valid-cursor"}),
            422,
            "invalid_cursor",
        )
        _assert_error(
            client.get("/api/v1/opportunities", params={"limit": 101}),
            422,
            "validation_error",
        )


def test_patch_me_time_zone_persists_per_user_and_validates(auth_env: None, engine: Engine) -> None:
    adapter_a = FakeGoogleAdapter()
    adapter_b = FakeGoogleAdapter(
        GoogleIdentity(
            subject="google-sub-grace",
            email="grace@example.test",
            display_name="Grace Student",
            avatar_url=None,
        )
    )
    with _client(adapter_a) as client_a, _client(adapter_b) as client_b:
        _login(client_a, adapter_a)
        _login(client_b, adapter_b)
        me_a = client_a.get("/api/v1/me").json()
        me_b = client_b.get("/api/v1/me").json()
        assert me_a["time_zone"] is None
        assert me_b["time_zone"] is None

        csrf_a = client_a.cookies.get("duewatch_csrf")
        assert csrf_a
        missing_origin = client_a.patch(
            "/api/v1/me",
            headers={"X-CSRF-Token": csrf_a},
            json={"time_zone": "Europe/London"},
        )
        _assert_error(missing_origin, 403, "invalid_origin")
        missing_csrf = client_a.patch(
            "/api/v1/me",
            headers={"Origin": ALLOWED_ORIGIN},
            json={"time_zone": "Europe/London"},
        )
        _assert_error(missing_csrf, 403, "csrf_failed")
        unknown_field = client_a.patch(
            "/api/v1/me",
            headers=_mutation_headers(client_a),
            json={"time_zone": "Europe/London", "email": "evil@example.test"},
        )
        _assert_error(unknown_field, 422, "validation_error")
        blank_zone = client_a.patch(
            "/api/v1/me",
            headers=_mutation_headers(client_a),
            json={"time_zone": "   "},
        )
        _assert_error(blank_zone, 422, "validation_error")
        invalid_zone = client_a.patch(
            "/api/v1/me",
            headers=_mutation_headers(client_a),
            json={"time_zone": "Mars/Olympus"},
        )
        _assert_error(invalid_zone, 422, "invalid_time_zone")
        assert client_a.get("/api/v1/me").json()["time_zone"] is None

        updated_a = client_a.patch(
            "/api/v1/me",
            headers=_mutation_headers(client_a),
            json={"time_zone": "  Europe/London  "},
        )
        assert updated_a.status_code == 200
        assert updated_a.headers["cache-control"] == "no-store"
        assert updated_a.json()["time_zone"] == "Europe/London"
        assert updated_a.json()["id"] == me_a["id"]

        updated_b = client_b.patch(
            "/api/v1/me",
            headers=_mutation_headers(client_b),
            json={"time_zone": "America/New_York"},
        )
        assert updated_b.status_code == 200
        assert updated_b.json()["time_zone"] == "America/New_York"
        assert client_a.get("/api/v1/me").json()["time_zone"] == "Europe/London"

    with engine.connect() as connection:
        rows = connection.execute(text("SELECT id, time_zone FROM users")).mappings().all()
    zones = {str(row["id"]): row["time_zone"] for row in rows}
    assert zones == {
        me_a["id"]: "Europe/London",
        me_b["id"]: "America/New_York",
    }


def test_atomic_opportunity_create_with_deadlines_and_documents_and_dashboard(
    auth_env: None, engine: Engine
) -> None:
    adapter = FakeGoogleAdapter()
    with _client(adapter) as client:
        _login(client, adapter)
        headers = _mutation_headers(client)
        created = client.post(
            "/api/v1/opportunities",
            headers=headers,
            json={
                "title": "MSc Data Science",
                "deadlines": [
                    {
                        "kind": "final",
                        "local_year": 2031,
                        "local_month": 12,
                        "local_day": 27,
                        "time_zone": "Europe/London",
                        "state": "confirmed",
                        "source_snippet": "Apply by 27 December",
                    },
                    {
                        "kind": "documents",
                        "local_year": 2031,
                        "local_month": 12,
                        "local_day": 1,
                        "time_zone": "Etc/GMT+12",
                        "state": "confirmed",
                    },
                ],
                "documents": [
                    {"name": "Transcript", "deadline_index": 0, "sort_order": 2},
                    {"name": "CV", "sort_order": 1},
                ],
            },
        )
        assert created.status_code == 201
        opportunity_id = created.json()["id"]

        documents = client.get(f"/api/v1/opportunities/{opportunity_id}/documents")
        assert documents.status_code == 200
        assert documents.headers["cache-control"] == "no-store"
        items = documents.json()["items"]
        assert [item["name"] for item in items] == ["CV", "Transcript"]
        assert items[0]["deadline_id"] is None
        assert items[0]["required"] is True
        assert items[0]["is_complete"] is False
        assert items[1]["sort_order"] == 2
        assert items[1]["deadline_id"] is not None

        dashboard = client.get("/api/v1/dashboard")
        assert dashboard.status_code == 200
        assert dashboard.headers["cache-control"] == "no-store"
        body = dashboard.json()
        assert body["truncated"] is False
        assert len(body["items"]) == 1
        item = body["items"][0]
        assert item["id"] == opportunity_id
        assert item["title"] == "MSc Data Science"
        assert [deadline["kind"] for deadline in item["deadlines"]] == ["documents", "final"]
        assert item["deadlines"][0]["requires_time_zone_confirmation"] is True
        assert item["deadlines"][1]["requires_time_zone_confirmation"] is False
        assert items[1]["deadline_id"] == item["deadlines"][1]["id"]

        assert (
            client.delete(f"/api/v1/opportunities/{opportunity_id}", headers=headers).status_code
            == 200
        )
        assert client.get("/api/v1/dashboard").json() == {"items": [], "truncated": False}

    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM opportunities")).scalar_one() == 1
        assert connection.execute(text("SELECT count(*) FROM deadlines")).scalar_one() == 2
        assert connection.execute(text("SELECT count(*) FROM documents")).scalar_one() == 2
        linked_deadline = connection.execute(
            text(
                "SELECT d.kind FROM documents doc JOIN deadlines d ON d.id = doc.deadline_id "
                "WHERE doc.name = 'Transcript'"
            )
        ).scalar_one()
    assert linked_deadline == "final"


def test_atomic_opportunity_create_rolls_back_on_invalid_nested_payload(
    auth_env: None, engine: Engine
) -> None:
    adapter = FakeGoogleAdapter()
    with _client(adapter) as client:
        _login(client, adapter)
        headers = _mutation_headers(client)
        invalid_deadline = client.post(
            "/api/v1/opportunities",
            headers=headers,
            json={
                "title": "Should not persist",
                "deadlines": [
                    {
                        "kind": "early",
                        "local_year": 2031,
                        "local_month": 12,
                        "local_day": 1,
                        "time_zone": "Europe/London",
                        "state": "confirmed",
                    },
                    {
                        "kind": "final",
                        "local_year": 2024,
                        "local_month": 3,
                        "local_day": 10,
                        "local_time": "02:30:00",
                        "time_zone": "America/New_York",
                        "state": "confirmed",
                    },
                ],
                "documents": [{"name": "Transcript"}],
            },
        )
        _assert_error(invalid_deadline, 422, "deadline_time_nonexistent")

        bad_index = client.post(
            "/api/v1/opportunities",
            headers=headers,
            json={
                "title": "Also should not persist",
                "deadlines": [
                    {
                        "kind": "final",
                        "local_year": 2031,
                        "local_month": 12,
                        "local_day": 27,
                        "time_zone": "Europe/London",
                        "state": "confirmed",
                    }
                ],
                "documents": [{"name": "Transcript", "deadline_index": 3}],
            },
        )
        _assert_error(bad_index, 422, "invalid_deadline_index")

        bad_zone = client.post(
            "/api/v1/opportunities",
            headers=headers,
            json={
                "title": "Still should not persist",
                "deadlines": [
                    {
                        "kind": "final",
                        "local_year": 2031,
                        "local_month": 12,
                        "local_day": 27,
                        "time_zone": "Mars/Olympus",
                    }
                ],
            },
        )
        _assert_error(bad_zone, 422, "invalid_time_zone")
        assert client.get("/api/v1/opportunities").json()["items"] == []
        assert client.get("/api/v1/dashboard").json()["items"] == []

    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM opportunities")).scalar_one() == 0
        assert connection.execute(text("SELECT count(*) FROM deadlines")).scalar_one() == 0
        assert connection.execute(text("SELECT count(*) FROM documents")).scalar_one() == 0


def test_dashboard_scopes_users_excludes_archived_and_caps_truncation(
    auth_env: None, engine: Engine
) -> None:
    adapter_a = FakeGoogleAdapter()
    adapter_b = FakeGoogleAdapter(
        GoogleIdentity(
            subject="google-sub-grace",
            email="grace@example.test",
            display_name="Grace Student",
            avatar_url=None,
        )
    )
    with _client(adapter_a) as client_a, _client(adapter_b) as client_b:
        _login(client_a, adapter_a)
        _login(client_b, adapter_b)
        me_a = client_a.get("/api/v1/me").json()
        headers_a = _mutation_headers(client_a)
        headers_b = _mutation_headers(client_b)

        archived = client_a.post(
            "/api/v1/opportunities", headers=headers_a, json={"title": "Archived"}
        )
        assert archived.status_code == 201
        archived_id = archived.json()["id"]
        assert (
            client_a.delete(f"/api/v1/opportunities/{archived_id}", headers=headers_a).status_code
            == 200
        )
        grace = client_b.post("/api/v1/opportunities", headers=headers_b, json={"title": "Grace's"})
        assert grace.status_code == 201

        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO opportunities (user_id, title, status) "
                    "SELECT CAST(:user_id AS uuid), 'Bulk ' || n, 'interested' "
                    "FROM generate_series(1, 201) AS n"
                ),
                {"user_id": me_a["id"]},
            )
            connection.execute(
                text(
                    "INSERT INTO deadlines "
                    "(user_id, opportunity_id, kind, local_month, local_day, state) "
                    "VALUES ("
                    "CAST(:user_id AS uuid), CAST(:opportunity_id AS uuid), "
                    "'final', 12, 27, 'suggested')"
                ),
                {"user_id": me_a["id"], "opportunity_id": archived_id},
            )

        dashboard_a = client_a.get("/api/v1/dashboard")
        assert dashboard_a.status_code == 200
        body_a = dashboard_a.json()
        assert body_a["truncated"] is True
        assert len(body_a["items"]) == 200
        titles_a = {item["title"] for item in body_a["items"]}
        assert "Archived" not in titles_a
        assert "Grace's" not in titles_a
        assert all(item["deadlines"] == [] for item in body_a["items"])

        dashboard_b = client_b.get("/api/v1/dashboard")
        assert dashboard_b.status_code == 200
        body_b = dashboard_b.json()
        assert body_b["truncated"] is False
        assert [item["title"] for item in body_b["items"]] == ["Grace's"]

    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM opportunities")).scalar_one() == 203


def test_documents_crud_cross_user_deadline_link_and_csrf(auth_env: None, engine: Engine) -> None:
    adapter_a = FakeGoogleAdapter()
    adapter_b = FakeGoogleAdapter(
        GoogleIdentity(
            subject="google-sub-grace",
            email="grace@example.test",
            display_name="Grace Student",
            avatar_url=None,
        )
    )
    with _client(adapter_a) as client_a, _client(adapter_b) as client_b:
        _login(client_a, adapter_a)
        _login(client_b, adapter_b)
        me_a = client_a.get("/api/v1/me").json()
        headers_a = _mutation_headers(client_a)
        headers_b = _mutation_headers(client_b)

        opportunity = client_a.post(
            "/api/v1/opportunities",
            headers=headers_a,
            json={
                "title": "Ada's Programme",
                "deadlines": [
                    {
                        "kind": "documents",
                        "local_year": 2031,
                        "local_month": 12,
                        "local_day": 1,
                        "time_zone": "Europe/London",
                        "state": "confirmed",
                    }
                ],
            },
        )
        assert opportunity.status_code == 201
        opportunity_id = opportunity.json()["id"]
        deadline_id = client_a.get(f"/api/v1/opportunities/{opportunity_id}/deadlines").json()[
            "items"
        ][0]["id"]

        other_opportunity = client_a.post(
            "/api/v1/opportunities",
            headers=headers_a,
            json={
                "title": "Ada's Second Programme",
                "deadlines": [
                    {
                        "kind": "final",
                        "local_year": 2032,
                        "local_month": 1,
                        "local_day": 15,
                        "time_zone": "Europe/London",
                        "state": "confirmed",
                    }
                ],
            },
        )
        assert other_opportunity.status_code == 201
        other_deadline_id = client_a.get(
            f"/api/v1/opportunities/{other_opportunity.json()['id']}/deadlines"
        ).json()["items"][0]["id"]

        documents_url = f"/api/v1/opportunities/{opportunity_id}/documents"
        created = client_a.post(
            documents_url,
            headers=headers_a,
            json={
                "name": "  Transcript  ",
                "deadline_id": deadline_id,
                "sort_order": 3,
            },
        )
        assert created.status_code == 201
        assert created.headers["cache-control"] == "no-store"
        document = created.json()
        document_id = document["id"]
        assert document["name"] == "Transcript"
        assert document["required"] is True
        assert document["is_complete"] is False
        assert document["sort_order"] == 3
        assert document["deadline_id"] == deadline_id

        _assert_error(
            client_a.post(
                documents_url,
                headers=headers_a,
                json={"name": "Borrowed Deadline", "deadline_id": other_deadline_id},
            ),
            404,
            "deadline_not_found",
        )
        _assert_error(
            client_a.post(
                documents_url,
                headers=headers_a,
                json={"name": "Injected", "user_id": "someone"},
            ),
            422,
            "validation_error",
        )

        second = client_a.post(
            documents_url,
            headers=headers_a,
            json={"name": "CV", "required": False, "is_complete": True, "sort_order": 1},
        )
        assert second.status_code == 201
        assert [item["name"] for item in client_a.get(documents_url).json()["items"]] == [
            "CV",
            "Transcript",
        ]

        missing_csrf = client_a.patch(
            f"/api/v1/documents/{document_id}",
            headers={"Origin": ALLOWED_ORIGIN},
            json={"is_complete": True},
        )
        _assert_error(missing_csrf, 403, "csrf_failed")
        invalid_update = client_a.patch(
            f"/api/v1/documents/{document_id}",
            headers=headers_a,
            json={"sort_order": -1},
        )
        _assert_error(invalid_update, 422, "validation_error")
        null_required = client_a.patch(
            f"/api/v1/documents/{document_id}",
            headers=headers_a,
            json={"required": None},
        )
        _assert_error(null_required, 422, "validation_error")

        updated = client_a.patch(
            f"/api/v1/documents/{document_id}",
            headers=headers_a,
            json={"name": "Official Transcript", "is_complete": True, "deadline_id": None},
        )
        assert updated.status_code == 200
        assert updated.json()["name"] == "Official Transcript"
        assert updated.json()["is_complete"] is True
        assert updated.json()["deadline_id"] is None

        _assert_error(
            client_b.get(documents_url),
            404,
            "opportunity_not_found",
        )
        _assert_error(
            client_b.post(documents_url, headers=headers_b, json={"name": "Hijack"}),
            404,
            "opportunity_not_found",
        )
        _assert_error(
            client_b.patch(
                f"/api/v1/documents/{document_id}",
                headers=headers_b,
                json={"name": "Hijacked"},
            ),
            404,
            "document_not_found",
        )
        _assert_error(
            client_b.delete(f"/api/v1/documents/{document_id}", headers=headers_b),
            404,
            "document_not_found",
        )

        no_csrf_delete = client_a.delete(
            f"/api/v1/documents/{second.json()['id']}",
            headers={"Origin": ALLOWED_ORIGIN},
        )
        _assert_error(no_csrf_delete, 403, "csrf_failed")
        deleted = client_a.delete(f"/api/v1/documents/{document_id}", headers=headers_a)
        assert deleted.status_code == 204
        assert deleted.headers["cache-control"] == "no-store"
        _assert_error(
            client_a.delete(f"/api/v1/documents/{document_id}", headers=headers_a),
            404,
            "document_not_found",
        )
        remaining = client_a.get(documents_url).json()["items"]
        assert [item["name"] for item in remaining] == ["CV"]

    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM documents")).scalar_one() == 1
        owners = connection.execute(text("SELECT user_id FROM documents")).scalars().all()
    assert [str(owner) for owner in owners] == [me_a["id"]]
