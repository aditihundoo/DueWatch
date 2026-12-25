"""Google sign-in, server-side sessions, CSRF-protected logout and `/me`."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session as ORMSession

from app.adapters.google_oauth import GoogleOAuthClient
from app.core.config import get_settings
from app.db.session import get_session_factory
from app.services.auth import (
    AUTH_CALLBACK_RATE_LIMIT,
    CSRF_COOKIE,
    CSRF_HEADER,
    OAUTH_FLOW_COOKIE,
    OAUTH_FLOW_COOKIE_PATH,
    OAUTH_FLOW_TTL,
    PROXY_CLIENT_IP_HEADER,
    PROXY_CLIENT_IP_SIGNATURE_HEADER,
    SESSION_COOKIE,
    AuthContext,
    AuthError,
    SignedIn,
    complete_google_login,
    enforce_auth_rate_limit,
    get_auth_context,
    resolve_auth_client_identity,
    resolve_google_oauth_config,
    revoke_session,
    start_google_login,
    update_user_time_zone,
    verify_state_change,
)

router = APIRouter(tags=["auth"])


class MeResponse(BaseModel):
    id: UUID
    email: str
    display_name: str | None = None
    avatar_url: str | None = None
    time_zone: str | None = None


class MeUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    time_zone: str = Field(min_length=1, max_length=64)


class LogoutResponse(BaseModel):
    status: Literal["ok"]


def _me_response(user: object) -> MeResponse:
    return MeResponse.model_validate(user, from_attributes=True)


def _verify_state_change(request: Request, auth: AuthContext) -> None:
    settings = get_settings()
    verify_state_change(
        origin=request.headers.get("origin"),
        sec_fetch_site=request.headers.get("sec-fetch-site"),
        csrf_cookie=request.cookies.get(CSRF_COOKIE),
        csrf_header=request.headers.get(CSRF_HEADER),
        expected_csrf_hash=auth.session.csrf_token_hash,
        allowed_origins=settings.allowed_origin_list,
    )


@contextmanager
def _db_session() -> Iterator[ORMSession]:
    try:
        factory = get_session_factory()
    except RuntimeError as exc:
        raise AuthError(
            status_code=503,
            code="auth_unavailable",
            message="Sign-in is temporarily unavailable. Please try again.",
        ) from exc
    with factory() as db:
        yield db


def get_google_oauth_adapter() -> GoogleOAuthClient:
    settings = get_settings()
    config = resolve_google_oauth_config(settings)
    return GoogleOAuthClient(config)


def require_auth(request: Request) -> AuthContext:
    raw_session_token = request.cookies.get(SESSION_COOKIE)
    if not raw_session_token:
        raise AuthError(status_code=401, code="unauthorized", message="Sign in required.")
    with _db_session() as db:
        return get_auth_context(db, raw_session_token)


def _client_host(request: Request) -> str | None:
    return request.client.host if request.client else None


def _rate_limit_client(request: Request) -> str:
    settings = get_settings()
    return resolve_auth_client_identity(
        peer_host=_client_host(request),
        forwarded_client_ip=request.headers.get(PROXY_CLIENT_IP_HEADER),
        forwarded_signature=request.headers.get(PROXY_CLIENT_IP_SIGNATURE_HEADER),
        proxy_shared_secret=settings.proxy_shared_secret,
    )


def _clear_flow_cookie(response: Response) -> None:
    response.delete_cookie(
        key=OAUTH_FLOW_COOKIE,
        path=OAUTH_FLOW_COOKIE_PATH,
        secure=True,
        httponly=True,
        samesite="lax",
    )


def _set_session_cookies(response: Response, signed_in: SignedIn) -> None:
    response.set_cookie(
        key=SESSION_COOKIE,
        value=signed_in.session_token,
        max_age=signed_in.expires_in_seconds,
        path="/",
        secure=True,
        httponly=True,
        samesite="lax",
    )
    response.set_cookie(
        key=CSRF_COOKIE,
        value=signed_in.csrf_token,
        max_age=signed_in.expires_in_seconds,
        path="/",
        secure=True,
        httponly=False,
        samesite="lax",
    )


def _clear_session_cookies(response: Response) -> None:
    response.delete_cookie(
        key=SESSION_COOKIE,
        path="/",
        secure=True,
        httponly=True,
        samesite="lax",
    )
    response.delete_cookie(
        key=CSRF_COOKIE,
        path="/",
        secure=True,
        httponly=False,
        samesite="lax",
    )


@router.get("/auth/google/start")
def start_google_signin(
    request: Request,
    adapter: Annotated[GoogleOAuthClient, Depends(get_google_oauth_adapter)],
) -> RedirectResponse:
    settings = get_settings()
    config = resolve_google_oauth_config(settings)
    with _db_session() as db:
        flow = start_google_login(
            db,
            config=config,
            adapter=adapter,
            client_host=_rate_limit_client(request),
        )
    response = RedirectResponse(
        url=flow.authorization_url,
        status_code=302,
        headers={"Cache-Control": "no-store"},
    )
    response.set_cookie(
        key=OAUTH_FLOW_COOKIE,
        value=flow.cookie_value,
        max_age=int(OAUTH_FLOW_TTL.total_seconds()),
        path=OAUTH_FLOW_COOKIE_PATH,
        secure=True,
        httponly=True,
        samesite="lax",
    )
    return response


@router.get("/auth/google/callback")
def google_signin_callback(
    request: Request,
    adapter: Annotated[GoogleOAuthClient, Depends(get_google_oauth_adapter)],
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> Response:
    settings = get_settings()
    config = resolve_google_oauth_config(settings)
    with _db_session() as db:
        enforce_auth_rate_limit(
            db,
            scope="oauth_callback",
            client_host=_rate_limit_client(request),
            limit=AUTH_CALLBACK_RATE_LIMIT,
        )
        if error:
            raise AuthError(
                status_code=400,
                code="google_signin_cancelled",
                message="Google sign-in was cancelled or failed.",
            )
        signed_in = complete_google_login(
            db,
            config=config,
            adapter=adapter,
            code=code,
            state=state,
            flow_cookie=request.cookies.get(OAUTH_FLOW_COOKIE),
            previous_session_token=request.cookies.get(SESSION_COOKIE),
        )

    response = RedirectResponse(
        url="/",
        status_code=302,
        headers={"Cache-Control": "no-store"},
    )
    _clear_flow_cookie(response)
    _set_session_cookies(response, signed_in)
    return response


@router.get("/me", response_model=MeResponse)
def me(
    response: Response,
    auth: Annotated[AuthContext, Depends(require_auth)],
) -> MeResponse:
    response.headers["Cache-Control"] = "no-store"
    return _me_response(auth.user)


@router.patch("/me", response_model=MeResponse)
def update_me(
    payload: MeUpdate,
    request: Request,
    response: Response,
    auth: Annotated[AuthContext, Depends(require_auth)],
) -> MeResponse:
    _verify_state_change(request, auth)
    with _db_session() as db:
        user = update_user_time_zone(db, user_id=auth.user.id, time_zone=payload.time_zone)
    response.headers["Cache-Control"] = "no-store"
    return _me_response(user)


@router.post("/auth/logout", response_model=LogoutResponse)
def logout(
    request: Request,
    response: Response,
    auth: Annotated[AuthContext, Depends(require_auth)],
) -> LogoutResponse:
    _verify_state_change(request, auth)
    with _db_session() as db:
        revoke_session(db, auth.session.id)
    response.headers["Cache-Control"] = "no-store"
    _clear_session_cookies(response)
    return LogoutResponse(status="ok")
