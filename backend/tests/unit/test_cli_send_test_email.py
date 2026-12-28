"""Unit tests for the database-free Brevo test-email CLI."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.adapters.brevo import BrevoOutcomeUnknownError
from app.cli import send_test_email as cli
from app.domain.email import OPT_OUT_INSTRUCTIONS

BACKEND_ROOT = Path(__file__).resolve().parents[2]


class _FakeEmailClient:
    def __init__(self) -> None:
        self.calls: list[dict[str, str | None]] = []

    def send_email(
        self,
        *,
        to_email: str,
        to_name: str | None,
        subject: str,
        html_content: str,
        text_content: str,
    ) -> str:
        self.calls.append(
            {
                "to_email": to_email,
                "to_name": to_name,
                "subject": subject,
                "html_content": html_content,
                "text_content": text_content,
            }
        )
        return "message-1"


def _set_brevo_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BREVO_API_KEY", "cli-secret-key")
    monkeypatch.setenv("BREVO_SENDER_EMAIL", "sender@example.test")
    monkeypatch.setenv("BREVO_SENDER_NAME", "DueWatch")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("TEST_DATABASE_URL", raising=False)


def test_cli_sends_test_email_with_only_brevo_env_and_no_recipient_logging(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _set_brevo_env(monkeypatch)
    client = _FakeEmailClient()

    code = cli.run_test_email(
        send=True,
        to_address="recipient@example.test",
        client=client,
    )

    assert code == 0
    assert len(client.calls) == 1
    call = client.calls[0]
    assert call["to_email"] == "recipient@example.test"
    assert call["subject"] == "DueWatch test email"
    assert OPT_OUT_INSTRUCTIONS in str(call["text_content"])
    assert OPT_OUT_INSTRUCTIONS in str(call["html_content"])
    captured = capsys.readouterr()
    assert "Test email sent." in captured.out
    assert "recipient@example.test" not in captured.out + captured.err
    assert "sender@example.test" not in captured.out + captured.err
    assert "cli-secret-key" not in captured.out + captured.err


def test_cli_dry_run_does_not_send_and_missing_config_fails_cleanly(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _set_brevo_env(monkeypatch)
    client = _FakeEmailClient()

    assert cli.run_test_email(send=False, to_address=None, client=client) == 0
    assert client.calls == []
    assert "Dry run only" in capsys.readouterr().out

    monkeypatch.delenv("BREVO_API_KEY", raising=False)
    assert cli.run_test_email(send=True, to_address="recipient@example.test") == 1
    captured = capsys.readouterr()
    assert "BREVO_API_KEY" in captured.err
    assert "recipient@example.test" not in captured.out + captured.err

    _set_brevo_env(monkeypatch)
    assert cli.run_test_email(send=True, to_address=None) == 1
    assert "--to" in capsys.readouterr().err

    assert cli.run_test_email(send=True, to_address="not-an-email") == 1
    assert "Invalid recipient address" in capsys.readouterr().err


def test_cli_reports_unknown_outcome_without_retrying(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _set_brevo_env(monkeypatch)

    class _UnknownClient(_FakeEmailClient):
        def send_email(self, **kwargs: object) -> str:
            raise BrevoOutcomeUnknownError()

    code = cli.run_test_email(
        send=True,
        to_address="recipient@example.test",
        client=_UnknownClient(),
    )

    assert code == 1
    captured = capsys.readouterr()
    assert "outcome is unknown" in captured.err
    assert "recipient@example.test" not in captured.out + captured.err


def test_cli_module_runs_without_database_configuration() -> None:
    env = {
        key: value
        for key, value in os.environ.items()
        if key.upper() not in {"DATABASE_URL", "TEST_DATABASE_URL"}
    }
    env.update(
        {
            "BREVO_API_KEY": "cli-secret-key",
            "BREVO_SENDER_EMAIL": "sender@example.test",
            "PYTHONPATH": str(BACKEND_ROOT),
        }
    )
    completed = subprocess.run(
        [sys.executable, "-m", "app.cli.send_test_email"],
        cwd=BACKEND_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert "Dry run only" in completed.stdout
    assert "cli-secret-key" not in completed.stdout + completed.stderr
