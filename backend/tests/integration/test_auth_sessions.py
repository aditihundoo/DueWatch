"""Integration tests for Google sign-in sessions, CSRF, ownership and rate limits.

These tests write to and truncate tables in an explicit disposable
``TEST_DATABASE_URL`` whose database name contains ``test``. They never fall back
to ``DATABASE_URL``.
"""

from __future__ import annotations

import hashlib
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
from sqlalchemy.orm import Session as ORMSession

from alembic import command
from app.adapters.google_oauth import (
    GoogleTokenExchangeError,
    GoogleTokenValidationError,
)
from app.api.v1.auth import get_google_oauth_adapter
from app.core.config import get_settings
from app.db.session import _normalize_database_url, get_engine
from app.domain.auth import GoogleIdentity, pkce_challenge
from app.main import create_app
from app.services.auth import (
    OAUTH_FLOW_COOKIE,
    AuthError,
    enforce_auth_rate_limit,
    oauth_flow_cookie_name,
    sign_proxy_client_ip,
)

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
                "for auth integration tests."
            )
        pytest.skip("TEST_DATABASE_URL not set; run with disposable Postgres in Docker/CI.")

    database_name = (make_url(_normalize_database_url(url)).database or "").lower()
    if "test" not in database_name:
        pytest.fail(
            "Refusing auth integration tests: TEST_DATABASE_URL must point to a "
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
    def __init__(
        self,
        identity: GoogleIdentity | None = None,
        *,
        exchange_error: bool = False,
        validation_error: bool = False,
    ) -> None:
        self.identity = identity or GoogleIdentity(
            subject="google-sub-ada",
            email="ada@example.test",
            display_name="Ada Student",
            avatar_url="https://example.test/ada.png",
        )
        self.exchange_error = exchange_error
        self.validation_error = validation_error
        self.expected_nonces: set[str] = set()
        self.expected_challenges: set[str] = set()
        self.seen_code: str | None = None
        self.seen_verifier: str | None = None

    def authorization_url(self, *, state: str, nonce: str, code_challenge: str) -> str:
        self.expected_nonces.add(nonce)
        self.expected_challenges.add(code_challenge)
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
        if self.exchange_error:
            raise GoogleTokenExchangeError("simulated google exchange failure")
        assert pkce_challenge(code_verifier) in self.expected_challenges
        assert 43 <= len(code_verifier) <= 128
        self.seen_code = code
        self.seen_verifier = code_verifier
        return "fake-google-id-token"

    def verify_id_token(self, id_token: str, *, nonce: str) -> GoogleIdentity:
        if self.validation_error:
            raise GoogleTokenValidationError("simulated google validation failure")
        assert id_token == "fake-google-id-token"
        assert nonce in self.expected_nonces
        return self.identity


def _client(adapter: FakeGoogleAdapter) -> TestClient:
    app = create_app()
    app.dependency_overrides[get_google_oauth_adapter] = lambda: adapter
    return TestClient(app, base_url=BACKEND_URL)


def _set_cookie_headers(response: Any) -> list[str]:
    return list(response.headers.get_list("set-cookie"))


def _start_login(client: TestClient, adapter: FakeGoogleAdapter) -> tuple[str, str]:
    response = client.get("/api/v1/auth/google/start", follow_redirects=False)
    assert response.status_code == 302
    location = response.headers["location"]
    query = parse_qs(urlparse(location).query)
    state = query["state"][0]
    assert query["redirect_uri"] == [REDIRECT_URI]
    assert query["client_id"] == [CLIENT_ID]
    assert query["code_challenge_method"] == ["S256"]
    flow_cookies = [
        header
        for header in _set_cookie_headers(response)
        if header.startswith(f"{oauth_flow_cookie_name(state)}=")
    ]
    assert len(flow_cookies) == 1
    lowered = flow_cookies[0].lower()
    assert "httponly" in lowered
    assert "secure" in lowered
    assert "samesite=lax" in lowered
    assert "path=/api/v1/auth/google" in lowered
    assert adapter.seen_code is None
    return location, state


def _complete_login(
    client: TestClient,
    adapter: FakeGoogleAdapter,
    *,
    code: str = "google-auth-code",
) -> Any:
    location, state = _start_login(client, adapter)
    assert location
    response = client.get(
        "/api/v1/auth/google/callback",
        params={"code": code, "state": state},
        follow_redirects=False,
    )
    return response


def _login(
    client: TestClient,
    adapter: FakeGoogleAdapter,
    *,
    code: str = "google-auth-code",
) -> Any:
    response = _complete_login(client, adapter, code=code)
    assert response.status_code == 302
    assert response.headers["location"] == "/"
    headers = _set_cookie_headers(response)
    flow_headers = [header for header in headers if header.startswith(f"{OAUTH_FLOW_COOKIE}_")]
    session_headers = [header for header in headers if header.startswith("duewatch_session=")]
    csrf_headers = [header for header in headers if header.startswith("duewatch_csrf=")]
    assert len(session_headers) == 1
    assert len(csrf_headers) == 1
    assert len(flow_headers) == 1
    session_lower = session_headers[0].lower()
    assert "httponly" in session_lower
    assert "secure" in session_lower
    assert "samesite=lax" in session_lower
    assert "path=/" in session_lower
    csrf_lower = csrf_headers[0].lower()
    assert "httponly" not in csrf_lower
    assert "secure" in csrf_lower
    assert "samesite=lax" in csrf_lower
    assert "max-age=0" in flow_headers[0].lower()
    return response


def test_login_creates_user_session_and_me_returns_only_that_user(
    auth_env: None, engine: Engine
) -> None:
    adapter = FakeGoogleAdapter()
    with _client(adapter) as client:
        response = _login(client, adapter)

        assert adapter.seen_code == "google-auth-code"
        assert adapter.identity.email == "ada@example.test"
        session_token = client.cookies.get("duewatch_session")
        csrf_token = client.cookies.get("duewatch_csrf")
        assert session_token
        assert csrf_token
        flow_header = next(
            header
            for header in _set_cookie_headers(response)
            if header.startswith(f"{OAUTH_FLOW_COOKIE}_")
        )
        flow_cookie_name = flow_header.split("=", 1)[0]
        assert client.cookies.get(flow_cookie_name) in (None, "")

        me_response = client.get("/api/v1/me")
        assert me_response.status_code == 200
        assert me_response.headers["cache-control"] == "no-store"
        body = me_response.json()
        assert UUID(body["id"])
        assert body["email"] == "ada@example.test"
        assert body["display_name"] == "Ada Student"
        assert body["avatar_url"] == "https://example.test/ada.png"
        assert body["time_zone"] is None

    with engine.connect() as connection:
        user_row = connection.execute(text("SELECT * FROM users")).mappings().one()
        session_row = connection.execute(text("SELECT * FROM sessions")).mappings().one()
    assert user_row["google_sub"] == "google-sub-ada"
    assert session_row["user_id"] == user_row["id"]
    assert session_row["token_hash"] == hashlib.sha256(session_token.encode()).hexdigest()
    assert session_row["token_hash"] != session_token
    assert session_row["csrf_token_hash"] == hashlib.sha256(csrf_token.encode()).hexdigest()
    assert session_row["csrf_token_hash"] != csrf_token
    assert session_row["revoked_at"] is None
    assert session_row["expires_at"] > datetime.now(UTC)


def test_relogin_rotates_session_updates_profile_and_preserves_time_zone(
    auth_env: None, engine: Engine
) -> None:
    first_adapter = FakeGoogleAdapter()
    second_adapter = FakeGoogleAdapter(
        GoogleIdentity(
            subject="google-sub-ada",
            email="Ada.New@Example.test",
            display_name="Ada Lovelace",
            avatar_url=None,
        )
    )
    active_adapter = [first_adapter]
    app = create_app()
    app.dependency_overrides[get_google_oauth_adapter] = lambda: active_adapter[0]
    with TestClient(app, base_url=BACKEND_URL) as client:
        _login(client, first_adapter)
        first_token = client.cookies.get("duewatch_session")
        assert first_token
        me = client.get("/api/v1/me").json()
        user_id = me["id"]

        with engine.begin() as connection:
            connection.execute(
                text("UPDATE users SET time_zone = :zone WHERE id = :id"),
                {"zone": "Europe/London", "id": user_id},
            )

        active_adapter[0] = second_adapter
        response = _complete_login(client, second_adapter)
        assert response.status_code == 302
        second_token = client.cookies.get("duewatch_session")
        assert second_token
        assert second_token != first_token

        updated = client.get("/api/v1/me").json()
        assert updated["id"] == user_id
        assert updated["email"] == "ada.new@example.test"
        assert updated["display_name"] == "Ada Lovelace"
        assert updated["time_zone"] == "Europe/London"
        assert updated["avatar_url"] == "https://example.test/ada.png"

    with engine.connect() as connection:
        users = (
            connection.execute(text("SELECT id, email, display_name, time_zone FROM users"))
            .mappings()
            .all()
        )
        sessions = (
            connection.execute(
                text("SELECT token_hash, revoked_at FROM sessions ORDER BY created_at")
            )
            .mappings()
            .all()
        )
    assert len(users) == 1
    assert users[0]["email"] == "ada.new@example.test"
    assert len(sessions) == 2
    first_hash = hashlib.sha256(first_token.encode()).hexdigest()
    second_hash = hashlib.sha256(second_token.encode()).hexdigest()
    by_hash = {row["token_hash"]: row for row in sessions}
    assert by_hash[first_hash]["revoked_at"] is not None
    assert by_hash[second_hash]["revoked_at"] is None


def test_logout_accepts_configured_public_origin_when_backend_host_differs(
    auth_env: None, engine: Engine
) -> None:
    adapter = FakeGoogleAdapter()
    with _client(adapter) as client:
        assert client.base_url.host == "duewatch-api.onrender.com"
        _login(client, adapter)
        csrf_token = client.cookies.get("duewatch_csrf")
        assert csrf_token

        response = client.post(
            "/api/v1/auth/logout",
            headers={"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": csrf_token},
        )
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}
        assert client.get("/api/v1/me").status_code == 401

    with engine.connect() as connection:
        revoked_at = connection.execute(text("SELECT revoked_at FROM sessions")).scalar_one()
    assert revoked_at is not None


def test_logout_requires_origin_and_csrf_and_revokes_only_current_session(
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
        csrf_a = client_a.cookies.get("duewatch_csrf")
        assert csrf_a

        missing_origin = client_a.post(
            "/api/v1/auth/logout",
            headers={"X-CSRF-Token": csrf_a},
        )
        assert missing_origin.status_code == 403
        assert missing_origin.json()["code"] == "invalid_origin"
        assert client_a.get("/api/v1/me").status_code == 200

        evil_origin = client_a.post(
            "/api/v1/auth/logout",
            headers={"Origin": "https://evil.example", "X-CSRF-Token": csrf_a},
        )
        assert evil_origin.status_code == 403
        assert evil_origin.json()["code"] == "invalid_origin"

        wrong_csrf = client_a.post(
            "/api/v1/auth/logout",
            headers={"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": "wrong-token"},
        )
        assert wrong_csrf.status_code == 403
        assert wrong_csrf.json()["code"] == "csrf_failed"
        assert client_a.get("/api/v1/me").status_code == 200

        same_origin_fetch = client_a.post(
            "/api/v1/auth/logout",
            headers={
                "Sec-Fetch-Site": "same-origin",
                "X-CSRF-Token": csrf_a,
            },
        )
        assert same_origin_fetch.status_code == 200
        assert same_origin_fetch.json() == {"status": "ok"}
        response_headers = _set_cookie_headers(same_origin_fetch)
        assert any(
            header.startswith("duewatch_session=") and "max-age=0" in header.lower()
            for header in response_headers
        )
        assert any(
            header.startswith("duewatch_csrf=") and "max-age=0" in header.lower()
            for header in response_headers
        )

        assert client_a.get("/api/v1/me").status_code == 401
        assert client_b.get("/api/v1/me").status_code == 200
        grace = client_b.get("/api/v1/me").json()

    with engine.connect() as connection:
        sessions = (
            connection.execute(
                text(
                    "SELECT u.email, s.revoked_at FROM sessions s "
                    "JOIN users u ON u.id = s.user_id ORDER BY u.email"
                )
            )
            .mappings()
            .all()
        )
    assert len(sessions) == 2
    revoked = {row["email"]: row["revoked_at"] for row in sessions}
    assert revoked["ada@example.test"] is not None
    assert revoked["grace@example.test"] is None
    assert grace["email"] == "grace@example.test"


def test_cross_user_me_is_scoped_to_each_session(auth_env: None) -> None:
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

        me_a = client_a.get("/api/v1/me")
        me_b = client_b.get("/api/v1/me")
        assert me_a.status_code == 200
        assert me_b.status_code == 200
        assert me_a.json()["email"] == "ada@example.test"
        assert me_b.json()["email"] == "grace@example.test"
        assert me_a.json()["id"] != me_b.json()["id"]


def test_invalid_state_and_google_errors_redirect_without_session(
    auth_env: None, engine: Engine
) -> None:
    adapter = FakeGoogleAdapter()
    with _client(adapter) as client:
        _, started_state = _start_login(client, adapter)
        started_cookie_name = oauth_flow_cookie_name(started_state)
        bad_state = client.get(
            "/api/v1/auth/google/callback",
            params={"code": "code", "state": "wrong-state"},
            follow_redirects=False,
        )
        assert bad_state.status_code == 302
        assert bad_state.headers["location"] == "/?auth_error=invalid_oauth_state"
        assert bad_state.headers["cache-control"] == "no-store"
        wrong_cookie_name = oauth_flow_cookie_name("wrong-state")
        assert any(
            header.startswith(f"{wrong_cookie_name}=") and "max-age=0" in header.lower()
            for header in _set_cookie_headers(bad_state)
        )
        assert client.cookies.get(started_cookie_name)
        assert client.get("/api/v1/me").status_code == 401

    exchange_failure = FakeGoogleAdapter(exchange_error=True)
    with _client(exchange_failure) as client:
        response = _complete_login(client, exchange_failure)
        assert response.status_code == 302
        assert response.headers["location"] == "/?auth_error=google_signin_failed"
        assert any(
            header.startswith(f"{OAUTH_FLOW_COOKIE}_") and "max-age=0" in header.lower()
            for header in _set_cookie_headers(response)
        )
        assert client.get("/api/v1/me").status_code == 401

    validation_failure = FakeGoogleAdapter(validation_error=True)
    with _client(validation_failure) as client:
        response = _complete_login(client, validation_failure)
        assert response.status_code == 302
        assert response.headers["location"] == "/?auth_error=invalid_google_token"
        assert client.get("/api/v1/me").status_code == 401

    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM users")).scalar_one() == 0
        assert connection.execute(text("SELECT count(*) FROM sessions")).scalar_one() == 0


def test_callback_error_clears_only_its_flow_cookie_and_keeps_other_tab(
    auth_env: None,
) -> None:
    adapter = FakeGoogleAdapter()
    with _client(adapter) as client:
        _, first_state = _start_login(client, adapter)
        _, second_state = _start_login(client, adapter)
        first_cookie = oauth_flow_cookie_name(first_state)
        second_cookie = oauth_flow_cookie_name(second_state)
        assert client.cookies.get(first_cookie)
        assert client.cookies.get(second_cookie)

        failed = client.get(
            "/api/v1/auth/google/callback",
            params={"state": first_state},
            follow_redirects=False,
        )
        assert failed.status_code == 302
        assert failed.headers["location"] == "/?auth_error=invalid_oauth_callback"
        assert client.cookies.get(first_cookie) in (None, "")
        assert client.cookies.get(second_cookie)

        completed = client.get(
            "/api/v1/auth/google/callback",
            params={"code": "second-tab-code", "state": second_state},
            follow_redirects=False,
        )
        assert completed.status_code == 302
        assert completed.headers["location"] == "/"
        assert client.cookies.get(second_cookie) in (None, "")
        assert client.get("/api/v1/me").status_code == 200


def test_concurrent_login_flows_in_multiple_tabs_do_not_overwrite_each_other(
    auth_env: None, engine: Engine
) -> None:
    adapter = FakeGoogleAdapter()
    with _client(adapter) as client:
        _, first_state = _start_login(client, adapter)
        _, second_state = _start_login(client, adapter)
        assert first_state != second_state
        first_cookie = oauth_flow_cookie_name(first_state)
        second_cookie = oauth_flow_cookie_name(second_state)
        assert first_cookie != second_cookie
        assert client.cookies.get(first_cookie)
        assert client.cookies.get(second_cookie)

        older_tab = client.get(
            "/api/v1/auth/google/callback",
            params={"code": "older-tab-code", "state": first_state},
            follow_redirects=False,
        )
        assert older_tab.status_code == 302
        assert older_tab.headers["location"] == "/"
        assert client.cookies.get(first_cookie) in (None, "")
        assert client.cookies.get(second_cookie)

        newer_tab = client.get(
            "/api/v1/auth/google/callback",
            params={"code": "newer-tab-code", "state": second_state},
            follow_redirects=False,
        )
        assert newer_tab.status_code == 302
        assert newer_tab.headers["location"] == "/"
        assert client.cookies.get(second_cookie) in (None, "")
        assert client.get("/api/v1/me").status_code == 200

    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM users")).scalar_one() == 1


def test_cancelled_google_consent_redirects_with_friendly_error_without_session(
    auth_env: None,
) -> None:
    adapter = FakeGoogleAdapter()
    with _client(adapter) as client:
        response = client.get(
            "/api/v1/auth/google/callback",
            params={"error": "access_denied", "state": "state"},
            follow_redirects=False,
        )
        assert response.status_code == 302
        assert response.headers["location"] == "/?auth_error=google_signin_cancelled"
        cancelled_cookie = oauth_flow_cookie_name("state")
        assert any(
            header.startswith(f"{cancelled_cookie}=") and "max-age=0" in header.lower()
            for header in _set_cookie_headers(response)
        )
        assert client.get("/api/v1/me").status_code == 401


def test_auth_rate_limit_persists_and_rejects_excess_attempts(
    auth_env: None, engine: Engine
) -> None:
    now = datetime(2026, 1, 1, 12, 0, 10, tzinfo=UTC)
    with ORMSession(engine) as db:
        enforce_auth_rate_limit(
            db,
            scope="test_scope",
            client_host="203.0.113.5",
            limit=2,
            window_seconds=60,
            now=now,
        )
        enforce_auth_rate_limit(
            db,
            scope="test_scope",
            client_host="203.0.113.5",
            limit=2,
            window_seconds=60,
            now=now,
        )
        with pytest.raises(AuthError) as exc_info:
            enforce_auth_rate_limit(
                db,
                scope="test_scope",
                client_host="203.0.113.5",
                limit=2,
                window_seconds=60,
                now=now,
            )
    assert exc_info.value.status_code == 429
    assert exc_info.value.code == "auth_rate_limited"

    with engine.connect() as connection:
        rows = (
            connection.execute(text("SELECT bucket_key, window_seconds, count FROM rate_limits"))
            .mappings()
            .all()
        )
    assert len(rows) == 1
    assert rows[0]["window_seconds"] == 60
    assert rows[0]["count"] == 3
    assert "203.0.113.5" not in rows[0]["bucket_key"]
    assert rows[0]["bucket_key"].startswith("test_scope:")


def test_auth_rate_limit_uses_signed_proxy_client_ip_and_falls_back(
    auth_env: None, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = "integration-proxy-secret"
    monkeypatch.setenv("PROXY_SHARED_SECRET", secret)
    get_settings.cache_clear()

    signed_a = {
        "X-Client-IP": "203.0.113.5",
        "X-Client-IP-Signature": sign_proxy_client_ip(secret, "203.0.113.5"),
    }
    signed_b = {
        "X-Client-IP": "203.0.113.6",
        "X-Client-IP-Signature": sign_proxy_client_ip(secret, "203.0.113.6"),
    }
    spoofed = {
        "X-Client-IP": "198.51.100.99",
        "X-Client-IP-Signature": "spoofed-signature",
    }

    with _client(FakeGoogleAdapter()) as client:
        for headers in (signed_a, signed_b, spoofed, spoofed):
            response = client.get(
                "/api/v1/auth/google/start",
                headers=headers,
                follow_redirects=False,
            )
            assert response.status_code == 302

    with engine.connect() as connection:
        rows = (
            connection.execute(
                text(
                    "SELECT bucket_key, count FROM rate_limits "
                    "WHERE bucket_key LIKE 'oauth_start:%'"
                )
            )
            .mappings()
            .all()
        )

    assert len(rows) == 3
    assert sorted(row["count"] for row in rows) == [1, 1, 2]
    bucket_keys = " ".join(row["bucket_key"] for row in rows)
    for leaked in ("203.0.113.5", "203.0.113.6", "198.51.100.99", secret, "testclient"):
        assert leaked not in bucket_keys
