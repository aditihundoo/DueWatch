# ADR 0003: Notifications and DB-Free Health Check

- **Status:** Accepted
- **Date:** 2026-12-22

## Context
Users want reliable reminders at $0 with no credit card and no paid domain. SMS is billed per message and requires carrier registration. Firebase adds unnecessary vendor coupling when open Web Push standards exist. Additionally, Render health checks must not accidentally keep Neon Postgres awake.

## Decision
- **Main notification channels:**
  - **Email via Brevo HTTPS API** (not SMTP; 300/day free, no card). Must be tested against real Gmail and Outlook inboxes in Phase 2 (reporting Inbox vs. Spam) before calling it reliable.
  - **Standard W3C Web Push with VAPID (`pywebpush`)**, encrypted payload strictly under 4,096 bytes. No Firebase.
  - **`.ics` calendar feed** (Phase 5) with revocable secret token.
- **Telegram:** Optional later, not blocking v1.
- **SMS:** Out of scope (breaks $0 invariant).
- **Reminder rules (Phase 2):** Deliver starting at `09:00` in the user's time zone, early enough to arrive before the deadline cutoff (`00:00` source-zone for date-only deadlines). Never send a backlog — skip elapsed offsets and send at most one reminder stating the actual days left.
- **Health vs. Readiness:** `GET /api/v1/health` (Render Health Check Path) performs **no DB query**. Database connectivity lives solely on `GET /api/v1/ready`.

## Alternatives Rejected
- **SMS providers (Twilio/SNS/Vonage):** Require payment and credit cards.
- **Firebase Cloud Messaging (FCM):** Unnecessary vendor lock-in compared to standard VAPID Web Push (`pywebpush`).
- **SMTP email:** Blocked/unreliable on many cloud networks and harder to debug than HTTPS APIs.
- **Combined health + DB ping:** Keeps Neon awake unnecessarily and wastes free CU-hours.
