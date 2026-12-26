"""Helpers for setting and clearing the per-flow OAuth state cookie."""

from __future__ import annotations

from fastapi import Response

from app.services.auth import (
    OAUTH_FLOW_COOKIE_PATH,
    OAUTH_FLOW_TTL,
    oauth_flow_cookie_name,
)


def set_oauth_flow_cookie(response: Response, *, cookie_name: str, value: str) -> None:
    response.set_cookie(
        key=cookie_name,
        value=value,
        max_age=int(OAUTH_FLOW_TTL.total_seconds()),
        path=OAUTH_FLOW_COOKIE_PATH,
        secure=True,
        httponly=True,
        samesite="lax",
    )


def clear_oauth_flow_cookie(response: Response, *, state: str | None) -> None:
    """Clear only the cookie belonging to the returned state, preserving other tabs."""
    if not state:
        return
    response.delete_cookie(
        key=oauth_flow_cookie_name(state),
        path=OAUTH_FLOW_COOKIE_PATH,
        secure=True,
        httponly=True,
        samesite="lax",
    )
