"""Brevo transactional email adapter over HTTPS (never SMTP).

Official API reference checked 2026-12-28:
- https://developers.brevo.com/reference/sendtransacemail

The API key is sent only in the ``api-key`` header. Exceptions carry fixed
codes and never include provider response bodies, recipient addresses or keys.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from app.domain.email import is_valid_email_address

BREVO_SEND_EMAIL_URL = "https://api.brevo.com/v3/smtp/email"
BREVO_TIMEOUT_SECONDS = 10.0


class BrevoError(Exception):
    """Base error raised by the Brevo adapter."""

    code = "provider_error"

    def __init__(self, message: str = "Brevo email request failed.") -> None:
        super().__init__(message)


class BrevoNotConfiguredError(BrevoError):
    code = "email_not_configured"


class BrevoTemporaryError(BrevoError):
    """A clear temporary failure (for example HTTP 429 or 5xx) safe to retry."""

    def __init__(
        self,
        code: str = "provider_unavailable",
        *,
        retry_after_seconds: int | None = None,
    ) -> None:
        super().__init__("Brevo email request failed temporarily.")
        self.code = code
        self.retry_after_seconds = retry_after_seconds


class BrevoPermanentError(BrevoError):
    """A non-retryable provider rejection (for example invalid request/auth)."""

    def __init__(self, code: str = "provider_rejected") -> None:
        super().__init__("Brevo rejected the email request.")
        self.code = code


class BrevoOutcomeUnknownError(BrevoError):
    """The request may have reached Brevo; automatic retry is forbidden."""

    code = "send_outcome_unknown"


@dataclass(frozen=True)
class BrevoConfig:
    api_key: str
    sender_email: str
    sender_name: str


class EmailClient(Protocol):
    def send_email(
        self,
        *,
        to_email: str,
        to_name: str | None,
        subject: str,
        html_content: str,
        text_content: str,
    ) -> str: ...


def build_brevo_config(
    *,
    api_key: str,
    sender_email: str,
    sender_name: str = "DueWatch",
) -> BrevoConfig:
    resolved_key = api_key.strip()
    resolved_sender = sender_email.strip()
    resolved_name = sender_name.strip() or "DueWatch"
    if not resolved_key or not resolved_sender:
        raise BrevoNotConfiguredError(
            "Set BREVO_API_KEY and BREVO_SENDER_EMAIL to enable email delivery."
        )
    if not is_valid_email_address(resolved_sender):
        raise BrevoNotConfiguredError("BREVO_SENDER_EMAIL must be a valid email address.")
    return BrevoConfig(
        api_key=resolved_key,
        sender_email=resolved_sender,
        sender_name=resolved_name[:255],
    )


def _retry_after_seconds(response: httpx.Response) -> int | None:
    raw = response.headers.get("Retry-After")
    if raw is None:
        return None
    try:
        value = int(raw.strip())
    except ValueError:
        return None
    return value if value > 0 else None


class BrevoEmailClient:
    """Small client around Brevo's single transactional-send endpoint."""

    def __init__(
        self,
        config: BrevoConfig,
        *,
        http_client: httpx.Client | None = None,
        timeout_seconds: float = BREVO_TIMEOUT_SECONDS,
    ) -> None:
        self._config = config
        self._http_client = http_client
        self._timeout_seconds = timeout_seconds

    def send_email(
        self,
        *,
        to_email: str,
        to_name: str | None,
        subject: str,
        html_content: str,
        text_content: str,
    ) -> str:
        if not is_valid_email_address(to_email):
            raise BrevoPermanentError("provider_rejected")
        payload: dict[str, Any] = {
            "sender": {
                "email": self._config.sender_email,
                "name": self._config.sender_name,
            },
            "to": [
                {
                    "email": to_email,
                    **({"name": to_name} if to_name else {}),
                }
            ],
            "subject": subject,
            "htmlContent": html_content,
            "textContent": text_content,
        }
        headers = {
            "accept": "application/json",
            "content-type": "application/json",
            "api-key": self._config.api_key,
        }
        try:
            if self._http_client is None:
                with httpx.Client(
                    timeout=self._timeout_seconds,
                    follow_redirects=False,
                ) as client:
                    response = client.post(
                        BREVO_SEND_EMAIL_URL,
                        headers=headers,
                        json=payload,
                    )
            else:
                response = self._http_client.post(
                    BREVO_SEND_EMAIL_URL,
                    headers=headers,
                    json=payload,
                )
        except httpx.TimeoutException as exc:
            # A timeout after dispatch has an unknown provider outcome: never
            # automatically retry it.
            raise BrevoOutcomeUnknownError() from exc
        except httpx.HTTPError as exc:
            raise BrevoOutcomeUnknownError() from exc

        status_code = response.status_code
        if 200 <= status_code < 300:
            try:
                body = response.json()
            except ValueError:
                body = None
            if isinstance(body, dict):
                message_id = body.get("messageId")
                if isinstance(message_id, str) and message_id:
                    return message_id
            return "accepted"
        if status_code == 429:
            raise BrevoTemporaryError(
                "provider_rate_limited",
                retry_after_seconds=_retry_after_seconds(response),
            )
        if status_code in (408, 504):
            # Provider timeout responses are ambiguous: the message may already
            # have been accepted, so never retry automatically.
            raise BrevoOutcomeUnknownError()
        if status_code in (500, 502, 503):
            raise BrevoTemporaryError("provider_unavailable")
        if status_code in (401, 403):
            raise BrevoPermanentError("provider_auth_failed")
        raise BrevoPermanentError("provider_rejected")
