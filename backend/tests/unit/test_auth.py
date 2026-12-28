"""Unit tests for Google OAuth adapter, PKCE, flow cookies, CSRF and config errors."""

from __future__ import annotations

import base64
import hashlib
import time
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlparse
from uuid import UUID, uuid4

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

from app.adapters.google_oauth import (
    GOOGLE_AUTHORIZATION_ENDPOINT,
    GOOGLE_CODE_EXCHANGE_ENDPOINT,
    GoogleOAuthClient,
    GoogleOAuthConfig,
    GoogleTokenExchangeError,
    GoogleTokenValidationError,
)
from app.api.errors import register_exception_handlers
from app.api.v1 import auth as auth_api
from app.core.config import Settings, get_settings
from app.domain.auth import GoogleIdentity, constant_time_equals, hash_token, pkce_challenge
from app.main import create_app
from app.services.auth import (
    CSRF_COOKIE,
    CSRF_HEADER,
    OAUTH_FLOW_COOKIE,
    OAUTH_FLOW_COOKIE_PATH,
    OAUTH_FLOW_TTL,
    AuthError,
    create_login_flow,
    decode_login_flow,
    oauth_flow_cookie_name,
    resolve_auth_client_identity,
    resolve_google_oauth_config,
    sign_proxy_client_ip,
    verify_csrf,
    verify_origin,
)

CLIENT_ID = "test-client-id.apps.googleusercontent.com"
CLIENT_SECRET = "test-client-secret"
REDIRECT_URI = "https://duewatch.test/api/v1/auth/google/callback"


def _rsa_key_pair() -> tuple[Any, Any]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return private_key, private_key.public_key()


class _StaticJWKClient:
    def __init__(self, public_key: Any) -> None:
        self._public_key = public_key

    def get_signing_key_from_jwt(self, token: str) -> Any:
        assert token
        return SimpleNamespace(key=self._public_key)


def _config() -> GoogleOAuthConfig:
    return GoogleOAuthConfig(
        client_id=CLIENT_ID,
        client_secret=CLIENT_SECRET,
        redirect_uri=REDIRECT_URI,
    )


def _id_token(private_key: Any, **overrides: Any) -> str:
    now = int(time.time())
    claims: dict[str, Any] = {
        "iss": "https://accounts.google.com",
        "aud": CLIENT_ID,
        "azp": CLIENT_ID,
        "sub": "google-sub-123",
        "email": "Student@Example.test",
        "email_verified": True,
        "name": "Ada Student",
        "picture": "https://example.test/avatar.png",
        "nonce": "nonce-123",
        "iat": now - 5,
        "exp": now + 3600,
    }
    claims.update(overrides)
    return jwt.encode(claims, private_key, algorithm="RS256", headers={"kid": "test-key"})


def test_pkce_challenge_matches_rfc7636_test_vector() -> None:
    verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
    assert pkce_challenge(verifier) == "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"


def test_token_hashing_and_constant_time_compare() -> None:
    assert hash_token("abc") == hashlib.sha256(b"abc").hexdigest()
    assert constant_time_equals("same", "same")
    assert not constant_time_equals("same", "different")


def test_authorization_url_uses_redirect_uri_env_and_pkce() -> None:
    adapter = GoogleOAuthClient(_config())
    url = adapter.authorization_url(
        state="state-value",
        nonce="nonce-value",
        code_challenge="challenge-value",
    )
    parsed = urlparse(url)
    params = parse_qs(parsed.query)

    assert f"{parsed.scheme}://{parsed.netloc}{parsed.path}" == GOOGLE_AUTHORIZATION_ENDPOINT
    assert params["client_id"] == [CLIENT_ID]
    assert params["redirect_uri"] == [REDIRECT_URI]
    assert params["response_type"] == ["code"]
    assert params["scope"] == ["openid email profile"]
    assert params["state"] == ["state-value"]
    assert params["nonce"] == ["nonce-value"]
    assert params["code_challenge"] == ["challenge-value"]
    assert params["code_challenge_method"] == ["S256"]


def test_exchange_code_posts_pkce_verifier_and_returns_id_token() -> None:
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["body"] = request.content.decode("utf-8")
        return httpx.Response(200, json={"id_token": "id-token-value", "access_token": "ignored"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        adapter = GoogleOAuthClient(_config(), http_client=client)
        id_token = adapter.exchange_code(code="auth-code", code_verifier="verifier-123")

    assert id_token == "id-token-value"
    assert captured["url"] == GOOGLE_CODE_EXCHANGE_ENDPOINT
    form = parse_qs(captured["body"])
    assert form["code"] == ["auth-code"]
    assert form["client_id"] == [CLIENT_ID]
    assert form["client_secret"] == [CLIENT_SECRET]
    assert form["redirect_uri"] == [REDIRECT_URI]
    assert form["grant_type"] == ["authorization_code"]
    assert form["code_verifier"] == ["verifier-123"]


def test_exchange_code_error_does_not_leak_secret_or_code() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": "invalid_grant"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        adapter = GoogleOAuthClient(_config(), http_client=client)
        with pytest.raises(GoogleTokenExchangeError) as exc_info:
            adapter.exchange_code(code="secret-code", code_verifier="secret-verifier")

    message = str(exc_info.value)
    assert CLIENT_SECRET not in message
    assert "secret-code" not in message
    assert "secret-verifier" not in message


def test_verify_id_token_returns_google_identity() -> None:
    private_key, public_key = _rsa_key_pair()
    adapter = GoogleOAuthClient(_config(), jwk_client=_StaticJWKClient(public_key))
    token = _id_token(private_key)

    identity = adapter.verify_id_token(token, nonce="nonce-123")

    assert identity == GoogleIdentity(
        subject="google-sub-123",
        email="Student@Example.test",
        display_name="Ada Student",
        avatar_url="https://example.test/avatar.png",
    )


@pytest.mark.parametrize(
    ("overrides", "match"),
    [
        ({"nonce": "different"}, "nonce"),
        ({"aud": "wrong-client"}, None),
        ({"iss": "https://evil.example"}, None),
        ({"exp": int(time.time()) - 60}, None),
        ({"email_verified": False}, "verified"),
        ({"email": ""}, "email"),
        ({"sub": ""}, "subject"),
    ],
)
def test_verify_id_token_rejects_invalid_claims(
    overrides: dict[str, Any], match: str | None
) -> None:
    private_key, public_key = _rsa_key_pair()
    adapter = GoogleOAuthClient(_config(), jwk_client=_StaticJWKClient(public_key))
    token = _id_token(private_key, **overrides)

    with pytest.raises(GoogleTokenValidationError, match=match):
        adapter.verify_id_token(token, nonce="nonce-123")


def test_verify_id_token_rejects_wrong_signing_key() -> None:
    private_key, _ = _rsa_key_pair()
    _, other_public_key = _rsa_key_pair()
    adapter = GoogleOAuthClient(_config(), jwk_client=_StaticJWKClient(other_public_key))
    token = _id_token(private_key)

    with pytest.raises(GoogleTokenValidationError):
        adapter.verify_id_token(token, nonce="nonce-123")


class _FakeAdapter:
    def __init__(self, config: GoogleOAuthConfig) -> None:
        self._config = config
        self.seen_state: str | None = None

    def authorization_url(self, *, state: str, nonce: str, code_challenge: str) -> str:
        self.seen_state = state
        return (
            f"{GOOGLE_AUTHORIZATION_ENDPOINT}?state={state}&nonce={nonce}"
            f"&code_challenge={code_challenge}&redirect_uri={self._config.redirect_uri}"
        )


def test_login_flow_cookie_round_trip_and_sig_checks() -> None:
    config = _config()
    adapter = _FakeAdapter(config)
    flow = create_login_flow(config=config, adapter=adapter)
    state = parse_qs(urlparse(flow.authorization_url).query)["state"][0]

    payload = decode_login_flow(
        flow.cookie_value,
        state=state,
        client_secret=config.client_secret,
    )
    assert payload.state == state
    assert payload.nonce
    assert 43 <= len(payload.code_verifier) <= 128

    tampered_payload = flow.cookie_value[:-1] + ("A" if flow.cookie_value[-1] != "A" else "B")
    with pytest.raises(AuthError) as exc_info:
        decode_login_flow(tampered_payload, state=state, client_secret=config.client_secret)
    assert exc_info.value.code == "invalid_oauth_state"

    with pytest.raises(AuthError) as exc_info:
        decode_login_flow(
            flow.cookie_value, state="wrong-state", client_secret=config.client_secret
        )
    assert exc_info.value.code == "invalid_oauth_state"

    with pytest.raises(AuthError) as exc_info:
        decode_login_flow(flow.cookie_value, state=state, client_secret="wrong-secret")
    assert exc_info.value.code == "invalid_oauth_state"


def test_concurrent_login_flows_use_independent_cookie_names() -> None:
    config = _config()
    first = create_login_flow(config=config, adapter=_FakeAdapter(config))
    second = create_login_flow(config=config, adapter=_FakeAdapter(config))
    first_state = parse_qs(urlparse(first.authorization_url).query)["state"][0]
    second_state = parse_qs(urlparse(second.authorization_url).query)["state"][0]

    assert first_state != second_state
    assert first.cookie_name == oauth_flow_cookie_name(first_state)
    assert second.cookie_name == oauth_flow_cookie_name(second_state)
    assert first.cookie_name != second.cookie_name
    assert first.cookie_name.startswith(f"{OAUTH_FLOW_COOKIE}_")

    first_payload = decode_login_flow(
        first.cookie_value, state=first_state, client_secret=config.client_secret
    )
    second_payload = decode_login_flow(
        second.cookie_value, state=second_state, client_secret=config.client_secret
    )
    assert first_payload.state == first_state
    assert second_payload.state == second_state
    assert first_payload.code_verifier != second_payload.code_verifier

    with pytest.raises(AuthError) as exc_info:
        decode_login_flow(
            second.cookie_value, state=first_state, client_secret=config.client_secret
        )
    assert exc_info.value.code == "invalid_oauth_state"


def test_expired_login_flow_cookie_is_rejected() -> None:
    config = _config()
    flow = create_login_flow(config=config, adapter=_FakeAdapter(config))
    state = parse_qs(urlparse(flow.authorization_url).query)["state"][0]

    with pytest.raises(AuthError) as exc_info:
        decode_login_flow(
            flow.cookie_value,
            state=state,
            client_secret=config.client_secret,
            now=datetime.now(UTC) + OAUTH_FLOW_TTL + timedelta(seconds=1),
        )
    assert exc_info.value.code == "invalid_oauth_state"


def test_origin_and_csrf_validation() -> None:
    verify_origin(
        origin="http://localhost:5173",
        sec_fetch_site=None,
        allowed_origins=["http://localhost:5173"],
    )
    verify_origin(origin=None, sec_fetch_site="same-origin", allowed_origins=[])

    for origin, sec_fetch_site in [
        ("https://evil.example", None),
        (None, "cross-site"),
        (None, None),
        ("null", None),
    ]:
        with pytest.raises(AuthError) as exc_info:
            verify_origin(
                origin=origin,
                sec_fetch_site=sec_fetch_site,
                allowed_origins=["http://localhost:5173"],
            )
        assert exc_info.value.code == "invalid_origin"

    token = "csrf-token-value"
    verify_csrf(
        csrf_cookie=token,
        csrf_header=token,
        expected_csrf_hash=hash_token(token),
    )
    for cookie, header in [
        (None, token),
        (token, None),
        (token, "wrong"),
        ("wrong", "wrong"),
    ]:
        with pytest.raises(AuthError) as exc_info:
            verify_csrf(
                csrf_cookie=cookie,
                csrf_header=header,
                expected_csrf_hash=hash_token(token),
            )
        assert exc_info.value.code == "csrf_failed"


def test_trusted_origin_falls_back_to_google_redirect_uri_and_rejects_foreign() -> None:
    settings = Settings(
        allowed_origins="",
        google_redirect_uri="https://duewatch-djm.pages.dev/api/v1/auth/google/callback",
    )
    assert settings.allowed_origin_list == ["https://duewatch-djm.pages.dev"]

    verify_origin(
        origin="https://duewatch-djm.pages.dev",
        sec_fetch_site=None,
        allowed_origins=settings.allowed_origin_list,
    )
    with pytest.raises(AuthError) as exc_info:
        verify_origin(
            origin="https://evil.example",
            sec_fetch_site=None,
            allowed_origins=settings.allowed_origin_list,
        )
    assert exc_info.value.code == "invalid_origin"


def test_explicit_allowed_origins_override_redirect_uri_origin() -> None:
    settings = Settings(
        allowed_origins="https://public.example/, http://localhost:5173",
        google_redirect_uri="https://other.example/api/v1/auth/google/callback",
    )
    assert settings.allowed_origin_list == ["https://public.example", "http://localhost:5173"]


def test_logout_uses_configured_public_origin_when_backend_host_differs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ALLOWED_ORIGINS", "")
    monkeypatch.setenv(
        "GOOGLE_REDIRECT_URI",
        "https://duewatch-djm.pages.dev/api/v1/auth/google/callback",
    )
    get_settings.cache_clear()
    csrf_token = "csrf-token-value"
    monkeypatch.setattr(auth_api, "_db_session", lambda: nullcontext(object()))
    monkeypatch.setattr(auth_api, "revoke_session", lambda db, session_id: None)

    app = create_app()
    app.dependency_overrides[auth_api.require_auth] = lambda: SimpleNamespace(
        session=SimpleNamespace(id=uuid4(), csrf_token_hash=hash_token(csrf_token))
    )
    headers = {
        "Origin": "https://duewatch-djm.pages.dev",
        CSRF_HEADER: csrf_token,
        "Cookie": f"{CSRF_COOKIE}={csrf_token}",
    }
    with TestClient(app, base_url="https://duewatch-api.onrender.com") as test_client:
        allowed = test_client.post("/api/v1/auth/logout", headers=headers)
        assert allowed.status_code == 200
        assert allowed.json() == {"status": "ok"}

        foreign = test_client.post(
            "/api/v1/auth/logout",
            headers={**headers, "Origin": "https://evil.example"},
        )
        assert foreign.status_code == 403
        assert foreign.json()["code"] == "invalid_origin"


def test_signed_proxy_client_ip_resolves_and_falls_back_safely() -> None:
    secret = "test-proxy-secret"
    signature = sign_proxy_client_ip(secret, "203.0.113.5")
    assert signature == "13b4da1eac50b303f9b433410c6980e629e28f5f5e182ab8c5de2e6f13e8182b"

    trusted = resolve_auth_client_identity(
        peer_host="10.0.0.1",
        forwarded_client_ip="203.0.113.5",
        forwarded_signature=signature,
        proxy_shared_secret=secret,
    )
    assert trusted == "proxy:203.0.113.5"

    other_client = resolve_auth_client_identity(
        peer_host="10.0.0.1",
        forwarded_client_ip="203.0.113.6",
        forwarded_signature=sign_proxy_client_ip(secret, "203.0.113.6"),
        proxy_shared_secret=secret,
    )
    assert other_client == "proxy:203.0.113.6"
    assert other_client != trusted

    peer_identity = resolve_auth_client_identity(
        peer_host="10.0.0.1",
        forwarded_client_ip=None,
        forwarded_signature=None,
        proxy_shared_secret=secret,
    )
    assert peer_identity == "peer:10.0.0.1"

    for forwarded_ip, forwarded_signature, configured_secret in [
        ("203.0.113.5", None, secret),
        (None, signature, secret),
        ("203.0.113.5", "spoofed", secret),
        ("203.0.113.6", signature, secret),
        ("not-an-ip", sign_proxy_client_ip(secret, "not-an-ip"), secret),
        ("203.0.113.5", signature, ""),
        ("203.0.113.5", signature, "wrong-secret"),
    ]:
        assert (
            resolve_auth_client_identity(
                peer_host="10.0.0.1",
                forwarded_client_ip=forwarded_ip,
                forwarded_signature=forwarded_signature,
                proxy_shared_secret=configured_secret,
            )
            == peer_identity
        )


def test_canonical_ipv6_proxy_identity_uses_signed_raw_value() -> None:
    secret = "test-proxy-secret"
    raw_ipv6 = "2001:0db8:0000:0000:0000:0000:0000:0001"
    identity = resolve_auth_client_identity(
        peer_host="10.0.0.1",
        forwarded_client_ip=raw_ipv6,
        forwarded_signature=sign_proxy_client_ip(secret, raw_ipv6),
        proxy_shared_secret=secret,
    )
    assert identity == "proxy:2001:db8::1"


def test_google_config_validation_messages() -> None:
    with pytest.raises(AuthError) as exc_info:
        resolve_google_oauth_config(
            Settings(
                google_client_id="",
                google_client_secret="",
                google_redirect_uri="",
            )
        )
    assert exc_info.value.status_code == 503
    assert exc_info.value.code == "google_oauth_not_configured"
    assert "GOOGLE_REDIRECT_URI" in exc_info.value.message

    with pytest.raises(AuthError) as exc_info:
        resolve_google_oauth_config(
            Settings(
                google_client_id="id",
                google_client_secret="secret",
                google_redirect_uri="not-a-url",
            )
        )
    assert exc_info.value.code == "google_oauth_not_configured"


def test_missing_google_credentials_do_not_break_app_or_health(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "")
    monkeypatch.setenv("GOOGLE_REDIRECT_URI", "")
    get_settings.cache_clear()
    test_client = TestClient(create_app(), base_url="https://testserver")

    health = test_client.get("/api/v1/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    start = test_client.get("/api/v1/auth/google/start")
    assert start.status_code == 503
    assert start.json() == {
        "code": "google_oauth_not_configured",
        "message": (
            "Google sign-in is not configured on this server. Set GOOGLE_CLIENT_ID, "
            "GOOGLE_CLIENT_SECRET, and GOOGLE_REDIRECT_URI."
        ),
        "details": None,
    }

    callback = test_client.get(
        "/api/v1/auth/google/callback",
        params={"code": "x", "state": "y"},
        follow_redirects=False,
    )
    assert callback.status_code == 302
    assert callback.headers["location"] == "/?auth_error=google_oauth_not_configured"
    assert callback.headers["cache-control"] == "no-store"

    me = test_client.get("/api/v1/me")
    assert me.status_code == 401
    assert me.json()["code"] == "unauthorized"


def test_login_flow_cookie_contains_signed_pkce_state() -> None:
    config = _config()
    flow = create_login_flow(config=config, adapter=_FakeAdapter(config))
    state = parse_qs(urlparse(flow.authorization_url).query)["state"][0]
    assert OAUTH_FLOW_COOKIE == "duewatch_oauth_flow"
    assert OAUTH_FLOW_COOKIE_PATH == "/api/v1/auth/google"
    assert flow.cookie_name == oauth_flow_cookie_name(state)
    assert state
    raw_part = flow.cookie_value.split(".", 1)[0]
    decoded = base64.urlsafe_b64decode(raw_part + "=" * (-len(raw_part) % 4))
    assert b'"verifier"' in decoded
    assert b'"nonce"' in decoded


def test_oauth_callback_errors_redirect_with_fixed_public_codes() -> None:
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/api/v1/auth/google/callback")
    def failing_callback(mode: str = "auth") -> None:
        if mode == "unexpected":
            raise RuntimeError("sensitive internal detail")
        raise AuthError(
            status_code=400,
            code="internal_unlisted_code",
            message="sensitive internal message",
        )

    with TestClient(app, raise_server_exceptions=False) as test_client:
        for mode, state in (("auth", "state-auth"), ("unexpected", "state-unexpected")):
            response = test_client.get(
                "/api/v1/auth/google/callback",
                params={"state": state, "mode": mode},
                follow_redirects=False,
            )
            assert response.status_code == 302
            assert response.headers["location"] == "/?auth_error=signin_failed"
            assert response.headers["cache-control"] == "no-store"
            assert "sensitive" not in response.text
            cleared = any(
                header.startswith(f"{oauth_flow_cookie_name(state)}=")
                and "max-age=0" in header.lower()
                for header in response.headers.get_list("set-cookie")
            )
            assert cleared

    with TestClient(app) as test_client:
        without_state = test_client.get(
            "/api/v1/auth/google/callback",
            follow_redirects=False,
        )
        assert without_state.headers["location"] == "/?auth_error=signin_failed"
        assert without_state.headers.get_list("set-cookie") == []


def test_google_callback_selects_flow_cookie_by_returned_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(
        allowed_origins="https://duewatch-djm.pages.dev",
        google_client_id="id",
        google_client_secret="secret",
        google_redirect_uri=REDIRECT_URI,
    )
    monkeypatch.setattr(auth_api, "get_settings", lambda: settings)
    monkeypatch.setattr(auth_api, "_db_session", lambda: nullcontext(object()))
    monkeypatch.setattr(auth_api, "enforce_auth_rate_limit", lambda *args, **kwargs: None)
    captured: dict[str, Any] = {}

    def fake_complete_google_login(db: Any, **kwargs: Any) -> SimpleNamespace:
        captured.update(kwargs)
        return SimpleNamespace(
            session_token="session-token",
            csrf_token="csrf-token",
            expires_in_seconds=60,
        )

    monkeypatch.setattr(auth_api, "complete_google_login", fake_complete_google_login)
    app = create_app()
    app.dependency_overrides[auth_api.get_google_oauth_adapter] = lambda: SimpleNamespace()
    first_state = "state-first"
    second_state = "state-second"
    first_name = oauth_flow_cookie_name(first_state)
    second_name = oauth_flow_cookie_name(second_state)
    with TestClient(app, base_url="https://duewatch-api.onrender.com") as test_client:
        response = test_client.get(
            "/api/v1/auth/google/callback",
            params={"code": "google-code", "state": second_state},
            headers={"Cookie": f"{first_name}=first-cookie; {second_name}=second-cookie"},
            follow_redirects=False,
        )
    assert response.status_code == 302
    assert response.headers["location"] == "/"
    assert captured["state"] == second_state
    assert captured["flow_cookie"] == "second-cookie"
    assert captured["code"] == "google-code"
    set_cookies = response.headers.get_list("set-cookie")
    assert any(
        header.startswith(f"{second_name}=") and "max-age=0" in header.lower()
        for header in set_cookies
    )
    assert not any(header.startswith(f"{first_name}=") for header in set_cookies)


class _FakeUserSession:
    def __init__(self, user: Any, *, select_error: Exception | None = None) -> None:
        self.user = user
        self.select_error = select_error
        self.commits = 0
        self.rollbacks = 0
        self.refreshed: list[Any] = []

    def scalar(self, _statement: Any) -> Any:
        if self.select_error is not None:
            raise self.select_error
        return self.user

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1

    def refresh(self, instance: Any) -> None:
        self.refreshed.append(instance)


def test_update_user_time_zone_validates_normalizes_and_persists() -> None:
    from app.db.models import User
    from app.services.auth import update_user_time_zone

    user = User(
        id=uuid4(),
        google_sub="google-sub",
        email="ada@example.test",
        display_name="Ada",
        time_zone=None,
    )
    session = _FakeUserSession(user)
    updated = update_user_time_zone(
        session,  # type: ignore[arg-type]
        user_id=user.id,
        time_zone="  Europe/London  ",
    )
    assert updated is user
    assert user.time_zone == "Europe/London"
    assert session.commits == 1
    assert session.refreshed == [user]

    normalized_user = User(
        id=uuid4(),
        google_sub="google-sub-2",
        email="kal@example.test",
        display_name="Kal",
        time_zone=None,
    )
    normalized_session = _FakeUserSession(normalized_user)
    update_user_time_zone(
        normalized_session,  # type: ignore[arg-type]
        user_id=normalized_user.id,
        time_zone="Asia/Calcutta",
    )
    assert normalized_user.time_zone == "Asia/Kolkata"
    assert normalized_session.commits == 1

    for invalid in ("Mars/Olympus", "", "   ", "x" * 65):
        with pytest.raises(AuthError) as exc_info:
            update_user_time_zone(
                _FakeUserSession(user),  # type: ignore[arg-type]
                user_id=user.id,
                time_zone=invalid,
            )
        assert exc_info.value.status_code == 422
        assert exc_info.value.code == "invalid_time_zone"

    with pytest.raises(AuthError) as exc_info:
        update_user_time_zone(
            _FakeUserSession(None),  # type: ignore[arg-type]
            user_id=user.id,
            time_zone="UTC",
        )
    assert exc_info.value.status_code == 401
    assert exc_info.value.code == "unauthorized"

    failing = _FakeUserSession(user, select_error=SQLAlchemyError("boom"))
    with pytest.raises(AuthError) as exc_info:
        update_user_time_zone(
            failing,  # type: ignore[arg-type]
            user_id=user.id,
            time_zone="UTC",
        )
    assert exc_info.value.status_code == 503
    assert exc_info.value.code == "account_unavailable"
    assert failing.rollbacks == 1


def test_update_user_settings_persists_email_switch_and_cancels_pending_email_rows() -> None:
    from app.db.models import User
    from app.services.auth import update_user_settings

    class _ExecuteResult:
        rowcount = 2

    class _SettingsSession(_FakeUserSession):
        def __init__(self, user: Any) -> None:
            super().__init__(user)
            self.executed: list[Any] = []

        def execute(self, statement: Any) -> Any:
            self.executed.append(statement)
            return _ExecuteResult()

    user = User(
        id=uuid4(),
        google_sub="google-sub-settings",
        email="ada@example.test",
        display_name="Ada",
        time_zone="UTC",
        email_reminders_enabled=False,
    )
    session = _SettingsSession(user)
    re_enabled = update_user_settings(
        session,  # type: ignore[arg-type]
        user_id=user.id,
        email_reminders_enabled=True,
    )
    assert re_enabled is user
    assert user.email_reminders_enabled is True
    assert session.executed == []
    assert session.commits == 1

    disabled = update_user_settings(
        session,  # type: ignore[arg-type]
        user_id=user.id,
        email_reminders_enabled=False,
    )
    assert disabled is user
    assert user.email_reminders_enabled is False
    assert len(session.executed) == 1
    compiled = str(session.executed[0])
    assert "DELETE FROM notifications" in compiled
    params = session.executed[0].compile().params
    assert "email" in params.values()
    assert "pending" in params.values()
    assert set(params.values()) >= {user.id}

    with pytest.raises(AuthError) as exc_info:
        update_user_settings(session, user_id=user.id)  # type: ignore[arg-type]
    assert exc_info.value.status_code == 422
    assert exc_info.value.code == "settings_empty"


def test_patch_me_requires_csrf_and_updates_time_zone(monkeypatch: pytest.MonkeyPatch) -> None:
    csrf_token = "csrf-token-value"
    user_id = uuid4()

    class _User:
        id = user_id
        email = "ada@example.test"
        display_name = "Ada"
        avatar_url = None
        time_zone = "UTC"
        email_reminders_enabled = True

    user = _User()
    monkeypatch.setattr(
        auth_api,
        "get_settings",
        lambda: Settings(
            allowed_origins="https://duewatch-djm.pages.dev",
            google_redirect_uri="https://duewatch-djm.pages.dev/api/v1/auth/google/callback",
        ),
    )
    monkeypatch.setattr(auth_api, "_db_session", lambda: nullcontext(object()))
    calls: list[dict[str, Any]] = []

    def _fake_update(
        db: Any,
        *,
        user_id: UUID,
        time_zone: str | None = None,
        email_reminders_enabled: bool | None = None,
    ) -> Any:
        calls.append(
            {
                "user_id": user_id,
                "time_zone": time_zone,
                "email_reminders_enabled": email_reminders_enabled,
            }
        )
        if time_zone is not None:
            user.time_zone = time_zone
        if email_reminders_enabled is not None:
            user.email_reminders_enabled = email_reminders_enabled
        return user

    monkeypatch.setattr(auth_api, "update_user_settings", _fake_update)

    app = create_app()
    app.dependency_overrides[auth_api.require_auth] = lambda: SimpleNamespace(
        user=user,
        session=SimpleNamespace(id=uuid4(), csrf_token_hash=hash_token(csrf_token)),
    )
    headers = {
        "Origin": "https://duewatch-djm.pages.dev",
        CSRF_HEADER: csrf_token,
        "Cookie": f"{CSRF_COOKIE}={csrf_token}",
    }
    with TestClient(app, base_url="https://duewatch-api.onrender.com") as test_client:
        missing_origin = test_client.patch(
            "/api/v1/me",
            headers={CSRF_HEADER: csrf_token, "Cookie": f"{CSRF_COOKIE}={csrf_token}"},
            json={"time_zone": "Europe/London"},
        )
        assert missing_origin.status_code == 403
        assert missing_origin.json()["code"] == "invalid_origin"

        bad_csrf = test_client.patch(
            "/api/v1/me",
            headers={
                "Origin": "https://duewatch-djm.pages.dev",
                CSRF_HEADER: "wrong-token",
                "Cookie": f"{CSRF_COOKIE}={csrf_token}",
            },
            json={"time_zone": "Europe/London"},
        )
        assert bad_csrf.status_code == 403
        assert bad_csrf.json()["code"] == "csrf_failed"

        unknown_field = test_client.patch(
            "/api/v1/me",
            headers=headers,
            json={"time_zone": "Europe/London", "email": "evil@example.test"},
        )
        assert unknown_field.status_code == 422
        assert unknown_field.json()["code"] == "validation_error"

        blank = test_client.patch("/api/v1/me", headers=headers, json={"time_zone": "   "})
        assert blank.status_code == 422
        assert blank.json()["code"] == "validation_error"

        updated = test_client.patch(
            "/api/v1/me", headers=headers, json={"time_zone": "Europe/London"}
        )
        assert updated.status_code == 200
        assert updated.headers["cache-control"] == "no-store"
        assert updated.json()["time_zone"] == "Europe/London"
        assert updated.json()["email_reminders_enabled"] is True
        assert calls == [
            {
                "user_id": user_id,
                "time_zone": "Europe/London",
                "email_reminders_enabled": None,
            }
        ]

        empty = test_client.patch("/api/v1/me", headers=headers, json={})
        assert empty.status_code == 422
        assert empty.json()["code"] == "validation_error"

        switched_off = test_client.patch(
            "/api/v1/me",
            headers=headers,
            json={"email_reminders_enabled": False},
        )
        assert switched_off.status_code == 200
        assert switched_off.json()["email_reminders_enabled"] is False
        assert calls[-1] == {
            "user_id": user_id,
            "time_zone": None,
            "email_reminders_enabled": False,
        }


def test_test_email_endpoint_requires_csrf_and_uses_only_signed_in_account(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    csrf_token = "csrf-token-value"
    user_id = uuid4()

    class _User:
        id = user_id
        email = "ada@example.test"
        display_name = "Ada"
        avatar_url = None
        time_zone = None
        email_reminders_enabled = False

    user = _User()
    settings = Settings(
        allowed_origins="https://duewatch-djm.pages.dev",
        google_redirect_uri="https://duewatch-djm.pages.dev/api/v1/auth/google/callback",
        email_sending_enabled=False,
    )
    monkeypatch.setattr(auth_api, "get_settings", lambda: settings)
    monkeypatch.setattr(auth_api, "_db_session", lambda: nullcontext(object()))
    calls: list[dict[str, Any]] = []

    def _fake_send(db: Any, *, user: Any, settings: Any) -> None:
        calls.append({"user": user, "settings": settings})

    monkeypatch.setattr(auth_api, "send_test_email_for_user", _fake_send)

    app = create_app()
    app.dependency_overrides[auth_api.require_auth] = lambda: SimpleNamespace(
        user=user,
        session=SimpleNamespace(id=uuid4(), csrf_token_hash=hash_token(csrf_token)),
    )
    headers = {
        "Origin": "https://duewatch-djm.pages.dev",
        CSRF_HEADER: csrf_token,
        "Cookie": f"{CSRF_COOKIE}={csrf_token}",
    }
    with TestClient(app, base_url="https://duewatch-api.onrender.com") as test_client:
        missing_origin = test_client.post(
            "/api/v1/me/test-email",
            headers={CSRF_HEADER: csrf_token, "Cookie": f"{CSRF_COOKIE}={csrf_token}"},
        )
        assert missing_origin.status_code == 403
        assert missing_origin.json()["code"] == "invalid_origin"

        bad_csrf = test_client.post(
            "/api/v1/me/test-email",
            headers={
                "Origin": "https://duewatch-djm.pages.dev",
                CSRF_HEADER: "wrong-token",
                "Cookie": f"{CSRF_COOKIE}={csrf_token}",
            },
        )
        assert bad_csrf.status_code == 403
        assert bad_csrf.json()["code"] == "csrf_failed"

        sent = test_client.post("/api/v1/me/test-email", headers=headers)
        assert sent.status_code == 200
        assert sent.headers["cache-control"] == "no-store"
        assert sent.json() == {"status": "sent"}
        assert calls == [{"user": user, "settings": settings}]
        assert user.email_reminders_enabled is False


def test_test_email_endpoint_surfaces_rate_limit_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services.email import EmailError

    csrf_token = "csrf-token-value"
    user = SimpleNamespace(
        id=uuid4(),
        email="ada@example.test",
        display_name="Ada",
        avatar_url=None,
        time_zone=None,
        email_reminders_enabled=True,
    )
    monkeypatch.setattr(
        auth_api,
        "get_settings",
        lambda: Settings(allowed_origins="https://duewatch-djm.pages.dev"),
    )
    monkeypatch.setattr(auth_api, "_db_session", lambda: nullcontext(object()))

    def _raise_rate_limit(db: Any, *, user: Any, settings: Any) -> None:
        raise EmailError(
            status_code=429,
            code="test_email_rate_limited",
            message="Too many test emails. Please wait and try again.",
        )

    monkeypatch.setattr(auth_api, "send_test_email_for_user", _raise_rate_limit)

    app = create_app()
    app.dependency_overrides[auth_api.require_auth] = lambda: SimpleNamespace(
        user=user,
        session=SimpleNamespace(id=uuid4(), csrf_token_hash=hash_token(csrf_token)),
    )
    headers = {
        "Origin": "https://duewatch-djm.pages.dev",
        CSRF_HEADER: csrf_token,
        "Cookie": f"{CSRF_COOKIE}={csrf_token}",
    }
    with TestClient(app, base_url="https://duewatch-api.onrender.com") as test_client:
        response = test_client.post("/api/v1/me/test-email", headers=headers)
        assert response.status_code == 429
        assert response.json()["code"] == "test_email_rate_limited"
        assert response.headers["cache-control"] == "no-store"
