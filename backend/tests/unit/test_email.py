"""Unit tests for email content, Brevo adapter and disabled dispatch behavior."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.adapters.brevo import (
    BREVO_SEND_EMAIL_URL,
    BrevoConfig,
    BrevoEmailClient,
    BrevoNotConfiguredError,
    BrevoOutcomeUnknownError,
    BrevoPermanentError,
    BrevoTemporaryError,
    build_brevo_config,
)
from app.core.config import Settings
from app.domain.email import (
    OPT_OUT_INSTRUCTIONS,
    email_retry_delay_seconds,
    is_valid_email_address,
    render_reminder_email,
    render_test_email,
)
from app.services.reminders import (
    EmailDispatchResult,
    dispatch_due_email_reminders,
)

TORONTO = ZoneInfo("America/Toronto")


def test_every_rendered_email_has_clear_opt_out_and_escapes_page_text() -> None:
    cutoff = datetime(2031, 1, 20, 17, 0, tzinfo=TORONTO).astimezone(UTC)
    now = datetime(2031, 1, 15, 10, 0, tzinfo=TORONTO).astimezone(UTC)
    reminder = render_reminder_email(
        opportunity_title='<script>alert("x")</script> & Programme',
        organisation="A <B> Org",
        kind="final",
        deadline_utc=cutoff,
        source_local_date=cutoff.astimezone(TORONTO).date(),
        source_time_zone="America/Toronto",
        source_time=cutoff.astimezone(TORONTO).time(),
        user_time_zone="America/Toronto",
        recipient_name="<Ada>",
        settings_url="https://duewatch.example",
        now=now,
    )

    assert "5 days left" in reminder.text_content
    assert "5 days left" in reminder.html_content
    assert OPT_OUT_INSTRUCTIONS in reminder.text_content
    assert OPT_OUT_INSTRUCTIONS in reminder.html_content
    assert "https://duewatch.example/settings" in reminder.text_content
    assert "https://duewatch.example/settings" in reminder.html_content
    assert "<script>" not in reminder.html_content
    assert "&lt;script&gt;" in reminder.html_content
    assert "<Ada>" not in reminder.html_content
    assert "&lt;Ada&gt;" in reminder.html_content
    assert "A &lt;B&gt; Org" in reminder.html_content

    catch_up = render_reminder_email(
        opportunity_title="Programme",
        organisation=None,
        kind="final",
        deadline_utc=cutoff,
        source_local_date=cutoff.astimezone(TORONTO).date(),
        source_time_zone="America/Toronto",
        source_time=None,
        user_time_zone="America/Toronto",
        recipient_name=None,
        settings_url=None,
        now=datetime(2031, 1, 19, 10, 0, tzinfo=TORONTO).astimezone(UTC),
        is_catch_up=True,
    )
    assert "1 day left" in catch_up.text_content
    assert "actual time remaining" in catch_up.text_content
    assert OPT_OUT_INSTRUCTIONS in catch_up.text_content
    assert OPT_OUT_INSTRUCTIONS in catch_up.html_content

    test_email = render_test_email(
        recipient_name="Ada",
        settings_url="https://duewatch.example",
    )
    assert test_email.subject == "DueWatch test email"
    assert OPT_OUT_INSTRUCTIONS in test_email.text_content
    assert OPT_OUT_INSTRUCTIONS in test_email.html_content
    assert "requested a test" in test_email.text_content


def test_email_validation_and_retry_backoff() -> None:
    assert is_valid_email_address("  person@example.test  ")
    for invalid in ("", "not-an-email", "a@b", "person@example.test\nBcc: x@y.z", "a @b.c"):
        assert not is_valid_email_address(invalid)

    assert email_retry_delay_seconds(1, base_seconds=300, max_seconds=3600) == 300
    assert email_retry_delay_seconds(2, base_seconds=300, max_seconds=3600) == 600
    assert email_retry_delay_seconds(3, base_seconds=300, max_seconds=3600) == 1200
    assert email_retry_delay_seconds(10, base_seconds=300, max_seconds=3600) == 3600
    assert (
        email_retry_delay_seconds(
            1,
            base_seconds=300,
            max_seconds=3600,
            retry_after_seconds=900,
        )
        == 900
    )
    assert (
        email_retry_delay_seconds(
            1,
            base_seconds=300,
            max_seconds=3600,
            retry_after_seconds=99999,
        )
        == 3600
    )
    with pytest.raises(ValueError):
        email_retry_delay_seconds(0, base_seconds=300, max_seconds=3600)


def test_brevo_config_requires_api_key_and_valid_sender() -> None:
    with pytest.raises(BrevoNotConfiguredError):
        build_brevo_config(api_key="", sender_email="sender@example.test")
    with pytest.raises(BrevoNotConfiguredError):
        build_brevo_config(api_key="key", sender_email="not-an-email")
    config = build_brevo_config(
        api_key="  key  ",
        sender_email=" sender@example.test ",
        sender_name=" ",
    )
    assert config == BrevoConfig(
        api_key="key",
        sender_email="sender@example.test",
        sender_name="DueWatch",
    )


def _brevo_client(handler: object) -> tuple[BrevoEmailClient, httpx.Client]:
    http_client = httpx.Client(transport=httpx.MockTransport(handler))  # type: ignore[arg-type]
    config = BrevoConfig(
        api_key="brevo-secret-key",
        sender_email="sender@example.test",
        sender_name="DueWatch",
    )
    return BrevoEmailClient(config, http_client=http_client), http_client


def test_brevo_client_sends_expected_https_payload_and_returns_message_id() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(201, json={"messageId": "message-123"})

    client, http_client = _brevo_client(handler)
    try:
        result = client.send_email(
            to_email="person@example.test",
            to_name="Ada",
            subject="Subject",
            html_content="<p>HTML</p>",
            text_content="Text",
        )
    finally:
        http_client.close()

    assert result == "message-123"
    assert len(seen) == 1
    request = seen[0]
    assert str(request.url) == BREVO_SEND_EMAIL_URL
    assert request.method == "POST"
    assert request.headers["api-key"] == "brevo-secret-key"
    assert request.headers["content-type"] == "application/json"
    assert request.headers["accept"] == "application/json"
    payload = json.loads(request.content)
    assert payload == {
        "sender": {"email": "sender@example.test", "name": "DueWatch"},
        "to": [{"email": "person@example.test", "name": "Ada"}],
        "subject": "Subject",
        "htmlContent": "<p>HTML</p>",
        "textContent": "Text",
    }


@pytest.mark.parametrize(
    ("status_code", "headers", "expected_error", "expected_code"),
    [
        (429, {"Retry-After": "120"}, BrevoTemporaryError, "provider_rate_limited"),
        (500, {}, BrevoTemporaryError, "provider_unavailable"),
        (503, {}, BrevoTemporaryError, "provider_unavailable"),
        (408, {}, BrevoOutcomeUnknownError, "send_outcome_unknown"),
        (504, {}, BrevoOutcomeUnknownError, "send_outcome_unknown"),
        (401, {}, BrevoPermanentError, "provider_auth_failed"),
        (400, {}, BrevoPermanentError, "provider_rejected"),
    ],
)
def test_brevo_client_maps_statuses_without_leaking_details(
    status_code: int,
    headers: dict[str, str],
    expected_error: type[Exception],
    expected_code: str,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status_code,
            headers=headers,
            json={"message": "provider detail with brevo-secret-key"},
        )

    client, http_client = _brevo_client(handler)
    try:
        with pytest.raises(expected_error) as exc_info:
            client.send_email(
                to_email="person@example.test",
                to_name=None,
                subject="Subject",
                html_content="<p>HTML</p>",
                text_content="Text",
            )
    finally:
        http_client.close()

    exc = exc_info.value
    assert exc.code == expected_code
    assert "brevo-secret-key" not in str(exc)
    assert "provider detail" not in str(exc)
    if isinstance(exc, BrevoTemporaryError):
        assert exc.retry_after_seconds == (120 if status_code == 429 else None)


def test_brevo_client_treats_timeouts_and_network_errors_as_unknown_outcome() -> None:
    for error in (
        httpx.ReadTimeout("private timeout detail"),
        httpx.ConnectError("private network detail"),
    ):

        def handler(request: httpx.Request, error: Exception = error) -> httpx.Response:
            raise error

        client, http_client = _brevo_client(handler)
        try:
            with pytest.raises(BrevoOutcomeUnknownError) as exc_info:
                client.send_email(
                    to_email="person@example.test",
                    to_name=None,
                    subject="Subject",
                    html_content="<p>HTML</p>",
                    text_content="Text",
                )
        finally:
            http_client.close()
        assert exc_info.value.code == "send_outcome_unknown"
        assert "private" not in str(exc_info.value)


class _ForbiddenClient:
    def send_email(self, **kwargs: object) -> str:
        raise AssertionError("provider must not be called")


def test_email_sending_flag_defaults_false_and_disabled_dispatch_touches_nothing() -> None:
    settings = Settings()
    assert settings.email_sending_enabled is False
    assert settings.email_daily_limit == 300

    result = dispatch_due_email_reminders(
        object(),  # type: ignore[arg-type]
        settings=settings,
        client=_ForbiddenClient(),  # type: ignore[arg-type]
        now=datetime(2031, 1, 15, 15, 0, tzinfo=UTC),
    )
    assert result == EmailDispatchResult()
