"""Framework-free email content, address validation and retry timing helpers.

Every rendered email includes clear instructions for turning email reminders
off. Opportunity and deadline text is escaped before entering HTML.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from app.domain.deadlines import DeadlineRuleError, normalize_time_zone

EMAIL_ADDRESS_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

OPT_OUT_INSTRUCTIONS = (
    "To turn off email reminders, sign in to DueWatch, open Settings, and turn off Email reminders."
)


@dataclass(frozen=True)
class RenderedEmail:
    subject: str
    html_content: str
    text_content: str


def is_valid_email_address(value: str) -> bool:
    candidate = value.strip()
    if not candidate or len(candidate) > 320 or "\n" in candidate or "\r" in candidate:
        return False
    return EMAIL_ADDRESS_PATTERN.fullmatch(candidate) is not None


def email_retry_delay_seconds(
    attempt: int,
    *,
    base_seconds: int,
    max_seconds: int,
    retry_after_seconds: int | None = None,
) -> int:
    """Exponential backoff for temporary email failures, capped at max_seconds."""
    if attempt < 1:
        raise ValueError("attempt must be at least 1")
    exponent = min(attempt - 1, 30)
    delay = min(base_seconds * (2**exponent), max_seconds)
    if retry_after_seconds is not None and retry_after_seconds > 0:
        delay = min(max(delay, retry_after_seconds), max_seconds)
    return int(delay)


def _user_zone(name: str) -> ZoneInfo | None:
    try:
        normalized = normalize_time_zone(name)
    except DeadlineRuleError:
        return None
    return ZoneInfo(normalized) if normalized else None


def _settings_link(settings_url: str | None) -> str | None:
    if not settings_url:
        return None
    return settings_url.rstrip("/") + "/settings"


def _opt_out_lines(settings_url: str | None) -> tuple[str, str]:
    link = _settings_link(settings_url)
    if link:
        text = f"{OPT_OUT_INSTRUCTIONS} Open {link} after signing in."
        html_text = (
            f"{html.escape(OPT_OUT_INSTRUCTIONS)} Open "
            f'<a href="{html.escape(link, quote=True)}">{html.escape(link)}</a> '
            "after signing in."
        )
        return text, html_text
    return OPT_OUT_INSTRUCTIONS, html.escape(OPT_OUT_INSTRUCTIONS)


def _deadline_sentence(
    *,
    kind: str,
    deadline_utc: datetime,
    source_local_date: date,
    source_time_zone: str | None,
    source_time: time | None,
    zone: ZoneInfo | None,
) -> str:
    kind_label = "Application opening" if kind == "opens" else "Deadline"
    if zone is None:
        effective_label = deadline_utc.strftime("%Y-%m-%d %H:%M UTC")
    else:
        effective = deadline_utc.astimezone(zone)
        effective_label = effective.strftime("%Y-%m-%d %H:%M %Z")
    if source_time is None:
        source_zone = f" in {source_time_zone}" if source_time_zone else ""
        return (
            f"{kind_label}: effective cutoff {effective_label}. "
            f"The source date is {source_local_date.isoformat()} (date only{source_zone})."
        )
    return f"{kind_label}: {effective_label}."


def render_reminder_email(
    *,
    opportunity_title: str,
    organisation: str | None,
    kind: str,
    deadline_utc: datetime,
    source_local_date: date,
    source_time_zone: str | None,
    source_time: time | None,
    user_time_zone: str,
    recipient_name: str | None,
    settings_url: str | None,
    now: datetime,
    is_catch_up: bool = False,
) -> RenderedEmail:
    zone = _user_zone(user_time_zone)
    if zone is None:
        raise ValueError("user_time_zone is invalid")
    local_now = now.astimezone(zone)
    local_cutoff = deadline_utc.astimezone(zone)
    days_left = max((local_cutoff.date() - local_now.date()).days, 0)
    day_word = "day" if days_left == 1 else "days"

    if kind == "opens":
        if days_left == 0:
            timing = "Applications open today"
            subject_action = "opens today"
        else:
            timing = f"Applications open in {days_left} {day_word}"
            subject_action = f"opens in {days_left} {day_word}"
    elif days_left == 0:
        timing = "Deadline is today"
        subject_action = "due today"
    else:
        timing = f"{days_left} {day_word} left"
        subject_action = f"{days_left} {day_word} left"

    title = opportunity_title.strip() or "Opportunity"
    org = (organisation or "").strip()
    greeting_name = (recipient_name or "").strip()
    greeting = f"Hi {greeting_name}," if greeting_name else "Hello,"
    deadline_sentence = _deadline_sentence(
        kind=kind,
        deadline_utc=deadline_utc,
        source_local_date=source_local_date,
        source_time_zone=source_time_zone,
        source_time=source_time,
        zone=zone,
    )
    catch_up_note = (
        "This is your current reminder with the actual time remaining." if is_catch_up else ""
    )
    opt_out_text, opt_out_html = _opt_out_lines(settings_url)
    subject = f"DueWatch: {title} {subject_action}"

    text_lines = [
        greeting,
        "",
        f"{timing}: {title}" + (f" ({org})" if org else ""),
        deadline_sentence,
    ]
    if catch_up_note:
        text_lines.append(catch_up_note)
    text_lines.extend(
        [
            "",
            "You are receiving this email because email reminders are enabled for your "
            "DueWatch account.",
            opt_out_text,
        ]
    )

    title_html = html.escape(title)
    org_html = f" ({html.escape(org)})" if org else ""
    html_parts = [
        f"<p>{html.escape(greeting)}</p>",
        f"<p><strong>{html.escape(timing)}:</strong> {title_html}{org_html}</p>",
        f"<p>{html.escape(deadline_sentence)}</p>",
    ]
    if catch_up_note:
        html_parts.append(f"<p>{html.escape(catch_up_note)}</p>")
    html_parts.extend(
        [
            "<hr>",
            "<p>You are receiving this email because email reminders are enabled for "
            "your DueWatch account.</p>",
            f"<p>{opt_out_html}</p>",
        ]
    )
    return RenderedEmail(
        subject=subject,
        html_content="".join(html_parts),
        text_content="\n".join(text_lines),
    )


def render_test_email(
    *,
    recipient_name: str | None,
    settings_url: str | None,
) -> RenderedEmail:
    greeting_name = (recipient_name or "").strip()
    greeting = f"Hi {greeting_name}," if greeting_name else "Hello,"
    opt_out_text, opt_out_html = _opt_out_lines(settings_url)
    text_content = "\n".join(
        [
            greeting,
            "",
            "This is a test email from DueWatch. Your email sending configuration works.",
            "",
            "You are receiving this email because you requested a test from DueWatch.",
            opt_out_text,
        ]
    )
    html_content = "".join(
        [
            f"<p>{html.escape(greeting)}</p>",
            "<p>This is a test email from DueWatch. Your email sending configuration works.</p>",
            "<hr>",
            "<p>You are receiving this email because you requested a test from DueWatch.</p>",
            f"<p>{opt_out_html}</p>",
        ]
    )
    return RenderedEmail(
        subject="DueWatch test email",
        html_content=html_content,
        text_content=text_content,
    )
