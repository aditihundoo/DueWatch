"""Framework-free authentication domain helpers."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from dataclasses import dataclass


@dataclass(frozen=True)
class GoogleIdentity:
    """Verified Google account claims used to create or update a user."""

    subject: str
    email: str
    display_name: str | None
    avatar_url: str | None


def generate_token(num_bytes: int = 32) -> str:
    """Generate a URL-safe, high-entropy opaque token."""
    return secrets.token_urlsafe(num_bytes)


def hash_token(token: str) -> str:
    """Hash a bearer/CSRF token before storing or comparing it server-side."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def pkce_challenge(verifier: str) -> str:
    """Compute the RFC 7636 S256 PKCE code challenge for a verifier."""
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def constant_time_equals(left: str, right: str) -> bool:
    """Compare two strings without leaking matching-prefix timing."""
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))
