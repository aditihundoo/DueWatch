# AGENTS.md — DueWatch

Engineering rules and architecture guide for agents and contributors working on **DueWatch** (keep app name in one config constant: `APP_NAME` in `backend/app/core/config.py`, exposed via `/api/v1/health`).

## Working Rules
1. Read `docs/SPEC.md` before starting any phase.
2. Work in phases (0 → 5). Do **one task at a time**. Never start the next phase until the user replies `"approved"`.
3. Before each phase, present an implementation plan (files, data changes, tests, risks) and wait for approval.
4. After each phase, provide a walkthrough: what was built, commands run, real test output, browser screenshots (when UI changes), known gaps.
5. Never claim something works unless you ran it. State explicitly if something could not be run.
6. Verify library APIs, free-tier limits, and model IDs against official docs before using them. Record external limits in `docs/LIMITS.md` with URL and date checked.
7. If the spec is ambiguous or wrong, stop and ask. Do not silently choose.
8. No placeholders, fake data in production paths, `TODO` stubs, or commented-out code presented as finished.
9. Ask before deleting files, dropping tables, running destructive commands, pushing to Git, or adding unapproved dependencies.
10. Never print, log, or commit secrets. The GitHub repository is public.

## Stack
- **Frontend:** React, TypeScript (`strict: true`), Vite, Tailwind CSS, TanStack Query, React Router (hosted on Cloudflare Pages).
- **API Proxy:** Cloudflare Pages Function (`frontend/functions/api/[[path]].ts`) forwarding `/api/*` to Render (`env.API_ORIGIN`). Uses `headers.getSetCookie()` (stripping origin `Domain`), `redirect: 'manual'`, and `AbortController` timeout.
- **Backend:** Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic (Dockerized on Render free tier; 512 MB RAM; sleeps after 15 min idle, ~1 min wake).
- **Database & Queue:** Neon Postgres (free tier, fixed 5-min autosuspend, 100 CU-hrs/mo). No Redis.
- **Scheduler:** Cloudflare Worker with Cron Trigger (`scheduler/`) calling authenticated `POST /api/v1/internal/tick` on Render. GitHub Actions is strictly CI/CD only — never app cron jobs.
- **Notifications (Phase 2+):** Brevo HTTPS API (not SMTP) and standard W3C Web Push with VAPID via `pywebpush` (no Firebase, no SMS). `.ics` feed in Phase 5. Telegram optional later.
- **Auth (Phase 1):** Google OAuth 2.0 / OIDC (PKCE) with server-side sessions (`HttpOnly`, `Secure`, `SameSite=Lax`) and CSRF protection.
- **Extraction / Monitoring (Phases 3–4):** `httpx`, `trafilatura` / `selectolax`, Gemini API free tier (`GEMINI_MODEL` env var). Public page content only.
- **Tooling:** `uv`, `ruff`, `mypy`, `pytest`; `pnpm`, ESLint, Prettier, Vitest, Playwright.

## Folder Layout
```
/backend
  app/{api,core,domain,services,adapters,db,cli}
  tests/{unit,integration,fixtures}
  alembic/
/frontend
  src/{pages,components,features,lib}
  functions/api/[[path]].ts
  e2e/
/scheduler
  src/index.ts
  wrangler.toml
  package.json
/docs  (SPEC.md, LIMITS.md, runbook.md, adr/)
/eval  (compact labelled excerpts/metadata and scoring script)
/.github/workflows  (ci.yml)
docker-compose.yml  .env.example  AGENTS.md  README.md
```
- Business logic lives in `domain` and `services`. **No framework imports in `domain`.**
- External systems (LLM, email, Web Push, HTTP fetch, clock) sit behind interfaces in `adapters`.

## Key Architectural Rules
- **Health vs. Readiness:** `GET /api/v1/health` (Render Health Check Path) **MUST NOT query Postgres** so Render never wakes Neon. DB checks live on `GET /api/v1/ready`.
- **Internal Tick:** `POST /api/v1/internal/tick` requires `X-Scheduler-Secret` verified with `hmac.compare_digest` (fail closed if unset). Processes a small, resumable, idempotent batch (`FOR UPDATE SKIP LOCKED`, stale-lock recovery, commit per job). Logs counts and internal IDs only — never URLs, emails, names, or page text.
- **Immediate User Actions (Phases 2–4):** User-initiated extraction and manual "check now" persist a job row first, then execute immediately in a FastAPI background task (UI shows progress); the scheduler tick retries on restart or failure.
- **Reminders (Phase 2):** Never send a backlog — skip elapsed offsets and send at most one reminder stating the actual days left. Deliver starting at **09:00 in the user's time zone**, early enough to arrive before the deadline cutoff. Keep `00:00` in the source time zone as the cutoff for date-only deadlines.
- **Email Deliverability Gate (Phase 2):** Test real Brevo HTTPS API delivery to both Gmail and Outlook inboxes and report Inbox vs. Spam before claiming email is reliable.
- **Deadlines:** `utc_instant` is nullable when year or time zone is unknown (never guess). "Anywhere on Earth" (`Etc/GMT+12`) is handled explicitly and flagged for confirmation.
- **Web Push:** Keep encrypted payloads under 4,096 bytes (~3,993 bytes plaintext JSON). Disable `404`/`410` endpoints.
- **Security:** Strict SSRF protection (HTTP/S ports 80/443, validate resolved IPv4/IPv6 on every redirect), Postgres-backed rate limits, escape page-derived text, test-only auth bypass must fail hard if enabled when `ENV=production`.
- **Public Logs:** Never log URLs, emails, names, secrets, or page content in CI or scheduler logs.

## Commands
### Backend (`/backend`)
- `uv sync --all-groups` (or `pip install -e ".[dev]"`)
- `uv run ruff check .` / `uv run ruff format --check .`
- `uv run mypy app`
- `uv run pytest` (unit + integration; integration uses `TEST_DATABASE_URL` or `DATABASE_URL`)
- `uv run uvicorn app.main:app --reload --port 8000`

### Frontend (`/frontend`)
- `pnpm install`
- `pnpm lint` / `pnpm format:check` / `pnpm typecheck`
- `pnpm test` (Vitest)
- `pnpm build`
- `pnpm test:e2e` (Playwright)

### Scheduler (`/scheduler`)
- `pnpm install`
- `pnpm typecheck`
- `pnpm test`

### Local Stack (root)
- `docker compose up --build`
- `docker compose down`

## Invariants (NEVER break these)
1. Nothing paid.
2. Users see only their own data.
3. Unconfirmed dates are never shown as confirmed.
4. Confirmed values are never overwritten automatically.
5. No duplicate notifications.
6. No silent failures.
7. No request to internal networks.
8. No private data sent to the LLM or written to public logs.
