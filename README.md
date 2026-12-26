# DueWatch

Zero-cost deadline and application tracker with page-change monitoring.

> **Status:** Phase 1 (Manual tracker) — Google sign-in with server-side sessions and user-scoped opportunity/deadline CRUD APIs are implemented; the tracker UI, dashboard, reminders, extraction, and monitoring come next.

## Architecture

- **`frontend/`** — React + TypeScript + Vite + Tailwind SPA hosted on Cloudflare Pages, with a same-origin Pages Function proxy at `functions/api/[[path]].ts` forwarding `/api/*` to the backend.
- **`backend/`** — Python 3.12 + FastAPI + Pydantic v2 + SQLAlchemy 2 + Alembic (Dockerized on Render free tier).
  - `GET /api/v1/health` — liveness check (never touches Postgres, so Render health checks do not wake Neon).
  - `GET /api/v1/ready` — readiness check (`SELECT 1` against Postgres).
  - `GET /api/v1/auth/google/start` / `GET /api/v1/auth/google/callback` — Google OAuth 2.0 + OIDC with PKCE (`/start` returns `503 google_oauth_not_configured` when Google env vars are blank; callback errors redirect to `/?auth_error=<fixed-code>`).
  - `GET`/`PATCH /api/v1/me` - current signed-in profile and CSRF-protected time-zone update (validated IANA zone; `401` when signed out).
  - `POST /api/v1/auth/logout` - CSRF-protected session revocation.
  - `GET`/`POST /api/v1/opportunities` - cursor-paginated opportunity list and atomic creation (optional `deadlines` and `documents`, saved in one transaction).
  - `GET /api/v1/dashboard` - active opportunities with their deadlines returned in one bounded query set (up to 200 opportunities, `truncated` flag).
  - `GET`/`PATCH`/`DELETE /api/v1/opportunities/{id}` - fetch, edit, and archive an opportunity (`DELETE` sets `archived_at`).
  - `GET`/`POST /api/v1/opportunities/{id}/deadlines` - cursor-paginated deadlines for an owned opportunity.
  - `PATCH`/`DELETE /api/v1/deadlines/{id}` - edit or remove a deadline, with DST/IANA-zone validation and computed `utc_instant` only when the year and zone are known.
  - `GET`/`POST /api/v1/opportunities/{id}/documents` and `PATCH`/`DELETE /api/v1/documents/{id}` - owner-scoped document checklist CRUD with optional deadline links.
  - All tracker routes require a session, scope every query to the signed-in user (other users' records return `404`), and reject client-supplied ownership fields. Mutations also require the same `Origin`/CSRF checks as logout.
  - `POST /api/v1/internal/tick` — authenticated internal batch endpoint (`X-Scheduler-Secret`, constant-time check). No-op zero-count response in Phase 0; Postgres job queue runner lands in Phase 2.
- **`scheduler/`** — Cloudflare Worker with an hourly Cron Trigger (`5 * * * *` UTC) calling `POST /api/v1/internal/tick`. GitHub Actions runs **CI/CD only**.
- **Database** — Neon Postgres (free tier, fixed 5-minute autosuspend).

## Local Development

```bash
cp .env.example .env
docker compose up --build
```

- Frontend: http://localhost:5173
- Backend: http://localhost:8000/api/v1/health
- Readiness (DB): http://localhost:8000/api/v1/ready

Google sign-in is optional for local startup: leave `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, and `GOOGLE_REDIRECT_URI` blank to keep the app running with sign-in returning `503`, or set them in `.env` (with `http://localhost:5173/api/v1/auth/google/callback` registered in Google Cloud) to test the full flow. See [docs/runbook.md](docs/runbook.md#google-sign-in-phase-1).

See [AGENTS.md](AGENTS.md), [docs/SPEC.md](docs/SPEC.md), [docs/LIMITS.md](docs/LIMITS.md), and [docs/runbook.md](docs/runbook.md).
