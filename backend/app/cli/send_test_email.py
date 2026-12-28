"""Send a Brevo test email without touching the database.

Reads only ``BREVO_API_KEY``, ``BREVO_SENDER_EMAIL`` and optional
``BREVO_SENDER_NAME``. Dry-runs by default; pass ``--send --to <address>`` to
send. Output never includes the recipient address, sender address, or API key.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence

from app.adapters.brevo import (
    BrevoConfig,
    BrevoEmailClient,
    BrevoError,
    BrevoNotConfiguredError,
    BrevoOutcomeUnknownError,
    BrevoPermanentError,
    BrevoTemporaryError,
    EmailClient,
    build_brevo_config,
)
from app.domain.email import is_valid_email_address, render_test_email


def _config_from_env() -> BrevoConfig:
    return build_brevo_config(
        api_key=os.environ.get("BREVO_API_KEY", ""),
        sender_email=os.environ.get("BREVO_SENDER_EMAIL", ""),
        sender_name=os.environ.get("BREVO_SENDER_NAME", "DueWatch"),
    )


def run_test_email(
    *,
    send: bool,
    to_address: str | None,
    client: EmailClient | None = None,
) -> int:
    try:
        config = _config_from_env()
    except BrevoNotConfiguredError as exc:
        print(f"Email configuration error: {exc}", file=sys.stderr)
        return 1

    if to_address is not None and not is_valid_email_address(to_address):
        print("Invalid recipient address.", file=sys.stderr)
        return 1
    if not send:
        print(
            "Brevo email configuration is valid. Dry run only; pass "
            "--send --to <address> to send a test email."
        )
        return 0
    if to_address is None:
        print("--to <address> is required with --send.", file=sys.stderr)
        return 1

    rendered = render_test_email(recipient_name=None, settings_url=None)
    resolved_client = client or BrevoEmailClient(config)
    try:
        resolved_client.send_email(
            to_email=to_address,
            to_name=None,
            subject=rendered.subject,
            html_content=rendered.html_content,
            text_content=rendered.text_content,
        )
    except BrevoTemporaryError as exc:
        print(f"Test email failed temporarily ({exc.code}).", file=sys.stderr)
        return 1
    except BrevoOutcomeUnknownError:
        print("Test email outcome is unknown. Check before retrying.", file=sys.stderr)
        return 1
    except BrevoPermanentError as exc:
        print(f"Test email was rejected ({exc.code}).", file=sys.stderr)
        return 1
    except BrevoError:
        print("Test email failed.", file=sys.stderr)
        return 1
    print("Test email sent.")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Validate Brevo email configuration and optionally send a test email. "
            "Uses only Brevo environment variables and never connects to the database."
        )
    )
    parser.add_argument(
        "--send",
        action="store_true",
        help="Actually send the test email (default is a dry run).",
    )
    parser.add_argument(
        "--to",
        dest="to_address",
        help="Recipient address for --send.",
    )
    args = parser.parse_args(argv)
    return run_test_email(send=bool(args.send), to_address=args.to_address)


if __name__ == "__main__":
    raise SystemExit(main())
