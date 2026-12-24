"""Framework-free authentication domain helpers."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from dataclasses import dataclass
from urllib.parse import urlsplit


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


def canonical_origin(value: str, *, allow_path: bool = False) -> str | None:
    """Return a canonical http(s) origin (``scheme://host[:port]``), or ``None``.

    Accepts either an ``Origin`` header value or an absolute URL and keeps only
    its origin, dropping default ports. Credentials, queries, fragments, paths
    (unless ``allow_path``), and non-http(s) schemes are rejected so comparisons
    stay exact and closed.
    """
    candidate = value.strip()
    if not candidate:
        return None
    try:
        parsed = urlsplit(candidate)
    except ValueError:
        return None
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        return None
    if parsed.username is not None or parsed.password is not None:
        return None
    if parsed.query or parsed.fragment:
        return None
    if not allow_path and parsed.path not in ("", "/"):
        return None
    hostname = parsed.hostname
    if not hostname:
        return None
    try:
        port = parsed.port
    except ValueError:
        return None
    host = f"[{hostname.lower()}]" if ":" in hostname else hostname.lower()
    default_port = 443 if scheme == "https" else 80
    if port is None or port == default_port:
        return f"{scheme}://{host}"
    return f"{scheme}://{host}:{port}"
