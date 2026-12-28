"""Authentication service: Google login flow, server sessions, CSRF and rate limits."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import ipaddress
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session as ORMSession

from app.adapters.google_oauth import (
    GoogleOAuthClient,
    GoogleOAuthConfig,
    GoogleOAuthError,
    GoogleTokenExchangeError,
    GoogleTokenValidationError,
)
from app.core.config import Settings
from app.db.models import RateLimit, User
from app.db.models import Session as AuthSession
from app.domain.auth import (
    GoogleIdentity,
    canonical_origin,
    constant_time_equals,
    generate_token,
    hash_token,
    pkce_challenge,
)
from app.domain.deadlines import DeadlineRuleError, normalize_time_zone
from app.services.reminders import cancel_pending_email_notifications

SESSION_COOKIE = "duewatch_session"
CSRF_COOKIE = "duewatch_csrf"
CSRF_HEADER = "X-CSRF-Token"
OAUTH_FLOW_COOKIE = "duewatch_oauth_flow"
OAUTH_FLOW_COOKIE_PATH = "/api/v1/auth/google"
OAUTH_FLOW_COOKIE_NAME_CONTEXT = "duewatch-oauth-flow-cookie-v1:"
PROXY_CLIENT_IP_HEADER = "X-Client-IP"
PROXY_CLIENT_IP_SIGNATURE_HEADER = "X-Client-IP-Signature"
PROXY_CLIENT_IP_SIGNATURE_CONTEXT = "duewatch-proxy-client-ip-v1:"

SESSION_TTL = timedelta(days=30)
OAUTH_FLOW_TTL = timedelta(minutes=10)

AUTH_RATE_WINDOW_SECONDS = 600
AUTH_START_RATE_LIMIT = 30
AUTH_CALLBACK_RATE_LIMIT = 60

GOOGLE_NOT_CONFIGURED_MESSAGE = (
    "Google sign-in is not configured on this server. Set GOOGLE_CLIENT_ID, "
    "GOOGLE_CLIENT_SECRET, and GOOGLE_REDIRECT_URI."
)
GOOGLE_MISCONFIGURED_MESSAGE = (
    "Google sign-in is misconfigured: GOOGLE_REDIRECT_URI must be an absolute "
    "http(s) URL without a fragment."
)


class AuthError(Exception):
    """Authentication failure mapped to the API's unified error shape."""

    def __init__(self, *, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


@dataclass(frozen=True)
class LoginFlow:
    authorization_url: str
    cookie_value: str
    cookie_name: str


def oauth_flow_cookie_name(state: str) -> str:
    """Return a per-flow cookie name so concurrent tabs do not overwrite each other."""
    digest = hashlib.sha256(f"{OAUTH_FLOW_COOKIE_NAME_CONTEXT}{state}".encode()).hexdigest()
    return f"{OAUTH_FLOW_COOKIE}_{digest[:16]}"


@dataclass(frozen=True)
class FlowPayload:
    state: str
    nonce: str
    code_verifier: str


@dataclass(frozen=True)
class SignedIn:
    user: User
    session_token: str
    csrf_token: str
    expires_in_seconds: int


@dataclass(frozen=True)
class AuthContext:
    session: AuthSession
    user: User


def resolve_google_oauth_config(settings: Settings) -> GoogleOAuthConfig:
    """Validate Google config at request time so the app still starts without it."""
    client_id = settings.google_client_id.strip()
    client_secret = settings.google_client_secret.strip()
    redirect_uri = settings.google_redirect_uri.strip()
    if not client_id or not client_secret or not redirect_uri:
        raise AuthError(
            status_code=503,
            code="google_oauth_not_configured",
            message=GOOGLE_NOT_CONFIGURED_MESSAGE,
        )

    parsed = urlsplit(redirect_uri)
    if parsed.scheme not in ("http", "https") or not parsed.netloc or parsed.fragment:
        raise AuthError(
            status_code=503,
            code="google_oauth_not_configured",
            message=GOOGLE_MISCONFIGURED_MESSAGE,
        )
    return GoogleOAuthConfig(
        client_id=client_id,
        client_secret=client_secret,
        redirect_uri=redirect_uri,
    )


def _flow_signing_key(client_secret: str) -> bytes:
    return hmac.new(
        client_secret.encode("utf-8"),
        b"duewatch-oauth-flow-v1",
        hashlib.sha256,
    ).digest()


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value.encode("ascii") + padding.encode("ascii"))


def _encode_flow_cookie(
    *,
    state: str,
    nonce: str,
    code_verifier: str,
    client_secret: str,
    expires_at: datetime,
) -> str:
    payload = {
        "state": state,
        "nonce": nonce,
        "verifier": code_verifier,
        "exp": int(expires_at.timestamp()),
    }
    payload_bytes = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    payload_part = _b64url_encode(payload_bytes)
    signature = hmac.new(
        _flow_signing_key(client_secret),
        payload_part.encode("ascii"),
        hashlib.sha256,
    ).digest()
    return f"{payload_part}.{_b64url_encode(signature)}"


def decode_login_flow(
    cookie_value: str | None,
    *,
    state: str | None,
    client_secret: str,
    now: datetime | None = None,
) -> FlowPayload:
    """Verify the signed, short-lived OAuth flow cookie and returned state."""
    current_time = now or datetime.now(UTC)
    if not cookie_value or not state or cookie_value.count(".") != 1:
        raise AuthError(
            status_code=400,
            code="invalid_oauth_state",
            message="Sign-in session expired or could not be verified. Please try again.",
        )

    payload_part, provided_signature = cookie_value.split(".", 1)
    expected_signature = _b64url_encode(
        hmac.new(
            _flow_signing_key(client_secret),
            payload_part.encode("ascii"),
            hashlib.sha256,
        ).digest()
    )
    if not constant_time_equals(provided_signature, expected_signature):
        raise AuthError(
            status_code=400,
            code="invalid_oauth_state",
            message="Sign-in session expired or could not be verified. Please try again.",
        )

    try:
        decoded = json.loads(_b64url_decode(payload_part).decode("utf-8"))
    except (ValueError, binascii.Error) as exc:
        raise AuthError(
            status_code=400,
            code="invalid_oauth_state",
            message="Sign-in session expired or could not be verified. Please try again.",
        ) from exc

    if not isinstance(decoded, dict):
        raise AuthError(
            status_code=400,
            code="invalid_oauth_state",
            message="Sign-in session expired or could not be verified. Please try again.",
        )

    stored_state = decoded.get("state")
    stored_nonce = decoded.get("nonce")
    stored_verifier = decoded.get("verifier")
    expires_at = decoded.get("exp")
    if (
        not isinstance(stored_state, str)
        or not isinstance(stored_nonce, str)
        or not isinstance(stored_verifier, str)
        or not isinstance(expires_at, int)
        or isinstance(expires_at, bool)
    ):
        raise AuthError(
            status_code=400,
            code="invalid_oauth_state",
            message="Sign-in session expired or could not be verified. Please try again.",
        )

    if not constant_time_equals(stored_state, state):
        raise AuthError(
            status_code=400,
            code="invalid_oauth_state",
            message="Sign-in session expired or could not be verified. Please try again.",
        )
    if current_time.timestamp() >= expires_at:
        raise AuthError(
            status_code=400,
            code="invalid_oauth_state",
            message="Sign-in session expired or could not be verified. Please try again.",
        )

    return FlowPayload(
        state=stored_state,
        nonce=stored_nonce,
        code_verifier=stored_verifier,
    )


def create_login_flow(
    *,
    config: GoogleOAuthConfig,
    adapter: GoogleOAuthClient,
    now: datetime | None = None,
) -> LoginFlow:
    current_time = now or datetime.now(UTC)
    state = generate_token(32)
    nonce = generate_token(32)
    code_verifier = generate_token(64)
    code_challenge = pkce_challenge(code_verifier)
    authorization_url = adapter.authorization_url(
        state=state,
        nonce=nonce,
        code_challenge=code_challenge,
    )
    cookie_value = _encode_flow_cookie(
        state=state,
        nonce=nonce,
        code_verifier=code_verifier,
        client_secret=config.client_secret,
        expires_at=current_time + OAUTH_FLOW_TTL,
    )
    return LoginFlow(
        authorization_url=authorization_url,
        cookie_value=cookie_value,
        cookie_name=oauth_flow_cookie_name(state),
    )


def sign_proxy_client_ip(secret: str, client_ip: str) -> str:
    """Return the hex HMAC-SHA256 signature expected from the Pages proxy."""
    message = f"{PROXY_CLIENT_IP_SIGNATURE_CONTEXT}{client_ip}".encode()
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


def resolve_auth_client_identity(
    *,
    peer_host: str | None,
    forwarded_client_ip: str | None,
    forwarded_signature: str | None,
    proxy_shared_secret: str,
) -> str:
    """Resolve the rate-limit client identity without trusting spoofable headers.

    A ``X-Client-IP`` value is trusted only when ``PROXY_SHARED_SECRET`` is
    configured and the accompanying HMAC signature verifies. Missing, malformed,
    or unverified forwarded values fall back to the direct network peer host.
    The returned identity is prefixed by source so proxy and peer values cannot
    collide in the hashed rate-limit bucket key.
    """
    secret = proxy_shared_secret.strip()
    if secret and forwarded_client_ip and forwarded_signature:
        candidate = forwarded_client_ip.strip()
        if candidate:
            expected = sign_proxy_client_ip(secret, candidate)
            provided = forwarded_signature.strip().lower()
            if constant_time_equals(provided, expected):
                try:
                    parsed_ip = ipaddress.ip_address(candidate)
                except ValueError:
                    pass
                else:
                    return f"proxy:{parsed_ip.compressed}"

    peer = (peer_host or "unknown").strip().lower()
    return f"peer:{peer or 'unknown'}"


def _hash_rate_limit_client(client_host: str | None) -> str:
    source = (client_host or "unknown").strip().lower()
    return hashlib.sha256(source.encode("utf-8")).hexdigest()[:32]


def enforce_auth_rate_limit(
    db: ORMSession,
    *,
    scope: str,
    client_host: str | None,
    limit: int,
    window_seconds: int = AUTH_RATE_WINDOW_SECONDS,
    now: datetime | None = None,
) -> None:
    """Apply a Postgres-backed sliding-window counter and commit the attempt."""
    current_time = now or datetime.now(UTC)
    bucket_key = f"{scope}:{_hash_rate_limit_client(client_host)}"
    epoch = int(current_time.timestamp())
    window_start = datetime.fromtimestamp(
        (epoch // window_seconds) * window_seconds,
        tz=UTC,
    )
    previous_start = window_start - timedelta(seconds=window_seconds)
    expires_at = window_start + timedelta(seconds=window_seconds * 2)

    try:
        db.execute(delete(RateLimit).where(RateLimit.expires_at < current_time))
        previous_count = (
            db.scalar(
                select(RateLimit.count).where(
                    RateLimit.bucket_key == bucket_key,
                    RateLimit.window_start == previous_start,
                    RateLimit.window_seconds == window_seconds,
                )
            )
            or 0
        )
        statement = (
            pg_insert(RateLimit)
            .values(
                id=uuid4(),
                bucket_key=bucket_key,
                window_start=window_start,
                window_seconds=window_seconds,
                count=1,
                expires_at=expires_at,
            )
            .on_conflict_do_update(
                constraint="uq_rate_limits_bucket_window",
                set_={
                    "count": RateLimit.count + 1,
                    "updated_at": func.now(),
                    "expires_at": expires_at,
                },
            )
            .returning(RateLimit.count)
        )
        current_count = db.execute(statement).scalar_one()
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise AuthError(
            status_code=503,
            code="auth_unavailable",
            message="Sign-in is temporarily unavailable. Please try again.",
        ) from exc

    elapsed = max(0.0, min(float(window_seconds), (current_time - window_start).total_seconds()))
    previous_weight = max(0.0, 1.0 - elapsed / window_seconds)
    estimated_count = previous_count * previous_weight + current_count
    if estimated_count > limit:
        raise AuthError(
            status_code=429,
            code="auth_rate_limited",
            message="Too many sign-in attempts. Please wait and try again.",
        )


def start_google_login(
    db: ORMSession,
    *,
    config: GoogleOAuthConfig,
    adapter: GoogleOAuthClient,
    client_host: str | None,
    now: datetime | None = None,
) -> LoginFlow:
    enforce_auth_rate_limit(
        db,
        scope="oauth_start",
        client_host=client_host,
        limit=AUTH_START_RATE_LIMIT,
        now=now,
    )
    return create_login_flow(config=config, adapter=adapter, now=now)


def complete_google_login(
    db: ORMSession,
    *,
    config: GoogleOAuthConfig,
    adapter: GoogleOAuthClient,
    code: str | None,
    state: str | None,
    flow_cookie: str | None,
    previous_session_token: str | None = None,
    now: datetime | None = None,
) -> SignedIn:
    current_time = now or datetime.now(UTC)
    payload = decode_login_flow(
        flow_cookie,
        state=state,
        client_secret=config.client_secret,
        now=current_time,
    )
    if not code:
        raise AuthError(
            status_code=400,
            code="invalid_oauth_callback",
            message="Google sign-in callback is missing the authorization code.",
        )

    try:
        id_token = adapter.exchange_code(code=code, code_verifier=payload.code_verifier)
        identity = adapter.verify_id_token(id_token, nonce=payload.nonce)
    except GoogleTokenExchangeError as exc:
        raise AuthError(
            status_code=502,
            code="google_signin_failed",
            message="Google sign-in could not be completed. Please try again.",
        ) from exc
    except GoogleTokenValidationError as exc:
        raise AuthError(
            status_code=401,
            code="invalid_google_token",
            message="Google sign-in could not be verified. Please try again.",
        ) from exc
    except GoogleOAuthError as exc:
        raise AuthError(
            status_code=502,
            code="google_signin_failed",
            message="Google sign-in could not be completed. Please try again.",
        ) from exc

    return _create_user_and_session(
        db,
        identity=identity,
        previous_session_token=previous_session_token,
        now=current_time,
    )


def _create_user_and_session(
    db: ORMSession,
    *,
    identity: GoogleIdentity,
    previous_session_token: str | None,
    now: datetime,
) -> SignedIn:
    email = identity.email.strip().lower()
    try:
        user = db.scalar(select(User).where(User.google_sub == identity.subject))
        if user is None:
            user = User(
                google_sub=identity.subject,
                email=email,
                display_name=identity.display_name,
                avatar_url=identity.avatar_url,
            )
            db.add(user)
            db.flush()
        else:
            changed = False
            if user.email != email:
                user.email = email
                changed = True
            if identity.display_name is not None and user.display_name != identity.display_name:
                user.display_name = identity.display_name
                changed = True
            if identity.avatar_url is not None and user.avatar_url != identity.avatar_url:
                user.avatar_url = identity.avatar_url
                changed = True
            if changed:
                db.flush()

        if previous_session_token:
            old_session = db.scalar(
                select(AuthSession).where(
                    AuthSession.token_hash == hash_token(previous_session_token),
                    AuthSession.revoked_at.is_(None),
                )
            )
            if old_session is not None:
                old_session.revoked_at = now

        session_token = generate_token(32)
        csrf_token = generate_token(32)
        db.add(
            AuthSession(
                user_id=user.id,
                token_hash=hash_token(session_token),
                csrf_token_hash=hash_token(csrf_token),
                expires_at=now + SESSION_TTL,
            )
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise AuthError(
            status_code=409,
            code="account_conflict",
            message="This Google account could not be linked. Please try again.",
        ) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise AuthError(
            status_code=503,
            code="auth_unavailable",
            message="Sign-in is temporarily unavailable. Please try again.",
        ) from exc

    return SignedIn(
        user=user,
        session_token=session_token,
        csrf_token=csrf_token,
        expires_in_seconds=int(SESSION_TTL.total_seconds()),
    )


def get_auth_context(
    db: ORMSession,
    raw_session_token: str | None,
    *,
    now: datetime | None = None,
) -> AuthContext:
    if not raw_session_token:
        raise AuthError(
            status_code=401,
            code="unauthorized",
            message="Sign in required.",
        )
    current_time = now or datetime.now(UTC)
    try:
        session_row = db.scalar(
            select(AuthSession).where(
                AuthSession.token_hash == hash_token(raw_session_token),
                AuthSession.revoked_at.is_(None),
                AuthSession.expires_at > current_time,
            )
        )
        if session_row is None:
            raise AuthError(
                status_code=401,
                code="unauthorized",
                message="Sign in required.",
            )
        user = db.get(User, session_row.user_id)
        if user is None:
            raise AuthError(
                status_code=401,
                code="unauthorized",
                message="Sign in required.",
            )
        return AuthContext(session=session_row, user=user)
    except AuthError:
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        raise AuthError(
            status_code=503,
            code="auth_unavailable",
            message="Sign-in is temporarily unavailable. Please try again.",
        ) from exc


def revoke_session(
    db: ORMSession,
    session_id: UUID,
    *,
    now: datetime | None = None,
) -> None:
    current_time = now or datetime.now(UTC)
    try:
        session_row = db.get(AuthSession, session_id)
        if session_row is not None and session_row.revoked_at is None:
            session_row.revoked_at = current_time
            db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise AuthError(
            status_code=503,
            code="auth_unavailable",
            message="Sign-in is temporarily unavailable. Please try again.",
        ) from exc


def update_user_settings(
    db: ORMSession,
    *,
    user_id: UUID,
    time_zone: str | None = None,
    email_reminders_enabled: bool | None = None,
) -> User:
    """Update validated account settings owned by the signed-in user."""
    normalized: str | None = None
    if time_zone is not None:
        try:
            normalized = normalize_time_zone(time_zone)
        except DeadlineRuleError as exc:
            raise AuthError(
                status_code=422,
                code="invalid_time_zone",
                message=exc.message,
            ) from exc
        if normalized is None:
            raise AuthError(
                status_code=422,
                code="invalid_time_zone",
                message="time_zone must be a valid IANA time zone name.",
            )
    if normalized is None and email_reminders_enabled is None:
        raise AuthError(
            status_code=422,
            code="settings_empty",
            message="Provide time_zone or email_reminders_enabled.",
        )

    try:
        user = db.scalar(select(User).where(User.id == user_id))
        if user is None:
            raise AuthError(
                status_code=401,
                code="unauthorized",
                message="Sign in required.",
            )
        changed = False
        if normalized is not None and user.time_zone != normalized:
            user.time_zone = normalized
            changed = True
        if email_reminders_enabled is not None:
            current_email_setting = getattr(user, "email_reminders_enabled", True)
            current_enabled = True if current_email_setting is None else bool(current_email_setting)
            if current_enabled != email_reminders_enabled:
                user.email_reminders_enabled = email_reminders_enabled
                changed = True
                if not email_reminders_enabled:
                    cancel_pending_email_notifications(db, user_id=user_id)
        if not changed:
            return user
        db.commit()
        db.refresh(user)
    except AuthError:
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        raise AuthError(
            status_code=503,
            code="account_unavailable",
            message="Account settings are temporarily unavailable. Please try again.",
        ) from exc
    return user


def update_user_time_zone(
    db: ORMSession,
    *,
    user_id: UUID,
    time_zone: str,
) -> User:
    """Validate and persist a user's IANA time zone on their own account."""
    return update_user_settings(db, user_id=user_id, time_zone=time_zone)


def verify_origin(
    *,
    origin: str | None,
    sec_fetch_site: str | None,
    allowed_origins: list[str],
) -> None:
    """Require an allowlisted Origin, or an explicit same-origin Fetch Metadata header."""
    if origin:
        allowed = {
            normalized
            for normalized in (canonical_origin(value) for value in allowed_origins)
            if normalized is not None
        }
        request_origin = canonical_origin(origin)
        if request_origin is None or request_origin not in allowed:
            raise AuthError(
                status_code=403,
                code="invalid_origin",
                message="Request origin is not allowed.",
            )
        return
    if sec_fetch_site and sec_fetch_site.strip().lower() == "same-origin":
        return
    raise AuthError(
        status_code=403,
        code="invalid_origin",
        message="Request origin is not allowed.",
    )


def verify_csrf(
    *,
    csrf_cookie: str | None,
    csrf_header: str | None,
    expected_csrf_hash: str,
) -> None:
    """Validate the double-submit CSRF token against the server-side session hash."""
    if not csrf_cookie or not csrf_header:
        raise AuthError(
            status_code=403,
            code="csrf_failed",
            message="CSRF validation failed.",
        )
    if not constant_time_equals(csrf_cookie, csrf_header):
        raise AuthError(
            status_code=403,
            code="csrf_failed",
            message="CSRF validation failed.",
        )
    if not constant_time_equals(hash_token(csrf_header), expected_csrf_hash):
        raise AuthError(
            status_code=403,
            code="csrf_failed",
            message="CSRF validation failed.",
        )


def verify_state_change(
    *,
    origin: str | None,
    sec_fetch_site: str | None,
    csrf_cookie: str | None,
    csrf_header: str | None,
    expected_csrf_hash: str,
    allowed_origins: list[str],
) -> None:
    verify_origin(
        origin=origin,
        sec_fetch_site=sec_fetch_site,
        allowed_origins=allowed_origins,
    )
    verify_csrf(
        csrf_cookie=csrf_cookie,
        csrf_header=csrf_header,
        expected_csrf_hash=expected_csrf_hash,
    )
