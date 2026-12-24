"""Google OAuth 2.0 / OpenID Connect adapter (PKCE, code exchange, ID token verification).

Official references checked 2026-12-24:
- https://developers.google.com/identity/openid-connect/openid-connect
- https://developers.google.com/identity/protocols/oauth2/native-app
"""

from __future__ import annotations

import hmac
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import urlencode

import httpx
import jwt
from jwt import PyJWKClient

from app.domain.auth import GoogleIdentity

GOOGLE_AUTHORIZATION_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_CODE_EXCHANGE_ENDPOINT = "https://oauth2.googleapis.com/token"
GOOGLE_JWKS_URI = "https://www.googleapis.com/oauth2/v3/certs"
GOOGLE_ISSUERS = ("https://accounts.google.com", "accounts.google.com")
GOOGLE_SCOPE = "openid email profile"


class GoogleOAuthError(Exception):
    """Base error raised by the Google OAuth adapter."""


class GoogleTokenExchangeError(GoogleOAuthError):
    """Authorization code exchange with Google failed."""


class GoogleTokenValidationError(GoogleOAuthError):
    """Google ID token failed signature or claim validation."""


@dataclass(frozen=True)
class GoogleOAuthConfig:
    client_id: str
    client_secret: str
    redirect_uri: str


class JWKClient(Protocol):
    """Minimal protocol for PyJWT's JWK client, allowing test doubles."""

    def get_signing_key_from_jwt(self, token: str) -> Any: ...


class GoogleOAuthClient:
    """Adapter around Google's HTTPS token endpoint and rotating JWKS."""

    def __init__(
        self,
        config: GoogleOAuthConfig,
        *,
        http_client: httpx.Client | None = None,
        jwk_client: JWKClient | None = None,
        timeout_seconds: float = 10.0,
    ) -> None:
        self._config = config
        self._http_client = http_client
        self._jwk_client = jwk_client
        self._timeout_seconds = timeout_seconds

    @property
    def config(self) -> GoogleOAuthConfig:
        return self._config

    def authorization_url(self, *, state: str, nonce: str, code_challenge: str) -> str:
        """Build Google's authorization-code + PKCE request URL."""
        params = {
            "client_id": self._config.client_id,
            "redirect_uri": self._config.redirect_uri,
            "response_type": "code",
            "scope": GOOGLE_SCOPE,
            "state": state,
            "nonce": nonce,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            "prompt": "select_account",
        }
        return f"{GOOGLE_AUTHORIZATION_ENDPOINT}?{urlencode(params)}"

    def _get_jwk_client(self) -> JWKClient:
        if self._jwk_client is None:
            self._jwk_client = PyJWKClient(
                GOOGLE_JWKS_URI,
                cache_keys=True,
                cache_jwk_set=True,
                lifespan=300,
                timeout=self._timeout_seconds,
            )
        return self._jwk_client

    def exchange_code(self, *, code: str, code_verifier: str) -> str:
        """Exchange a one-time authorization code for a Google ID token."""
        data = {
            "code": code,
            "client_id": self._config.client_id,
            "client_secret": self._config.client_secret,
            "redirect_uri": self._config.redirect_uri,
            "grant_type": "authorization_code",
            "code_verifier": code_verifier,
        }
        try:
            if self._http_client is None:
                with httpx.Client(timeout=self._timeout_seconds) as client:
                    response = client.post(GOOGLE_CODE_EXCHANGE_ENDPOINT, data=data)
            else:
                response = self._http_client.post(GOOGLE_CODE_EXCHANGE_ENDPOINT, data=data)
            response.raise_for_status()
            payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise GoogleTokenExchangeError("Google token exchange failed.") from exc

        if not isinstance(payload, dict):
            raise GoogleTokenExchangeError("Google token response was malformed.")
        id_token = payload.get("id_token")
        if not isinstance(id_token, str) or not id_token:
            raise GoogleTokenExchangeError("Google token response did not include an ID token.")
        return id_token

    def verify_id_token(self, id_token: str, *, nonce: str) -> GoogleIdentity:
        """Verify Google's ID token signature, issuer, audience, expiry and nonce."""
        try:
            signing_key = self._get_jwk_client().get_signing_key_from_jwt(id_token)
            claims = jwt.decode(
                id_token,
                signing_key.key,
                algorithms=["RS256"],
                audience=self._config.client_id,
                issuer=list(GOOGLE_ISSUERS),
                options={
                    "require": ["exp", "iat", "iss", "aud", "sub", "nonce"],
                },
            )
        except jwt.PyJWTError as exc:
            raise GoogleTokenValidationError("Google ID token is invalid.") from exc

        aud = claims.get("aud")
        if isinstance(aud, list) and len(aud) > 1 and claims.get("azp") != self._config.client_id:
            raise GoogleTokenValidationError("Google ID token has an unexpected authorized party.")

        token_nonce = claims.get("nonce")
        if not isinstance(token_nonce, str) or not hmac.compare_digest(token_nonce, nonce):
            raise GoogleTokenValidationError("Google ID token nonce does not match.")

        email_verified = claims.get("email_verified")
        if not (email_verified is True or email_verified == "true"):
            raise GoogleTokenValidationError("Google account email is not verified.")

        subject = claims.get("sub")
        email = claims.get("email")
        if not isinstance(subject, str) or not subject or len(subject) > 255:
            raise GoogleTokenValidationError("Google ID token subject is missing or invalid.")
        if not isinstance(email, str) or not email or len(email) > 320:
            raise GoogleTokenValidationError("Google ID token email is missing or invalid.")

        display_name_raw = claims.get("name")
        display_name = (
            display_name_raw.strip()[:255]
            if isinstance(display_name_raw, str) and display_name_raw.strip()
            else None
        )
        avatar_raw = claims.get("picture")
        avatar_url = avatar_raw if isinstance(avatar_raw, str) and avatar_raw else None

        return GoogleIdentity(
            subject=subject,
            email=email,
            display_name=display_name,
            avatar_url=avatar_url,
        )
