# DueWatch Runbook

Operational notes for the free-tier deployment. Keep updated as phases ship.

## Live Services

- **Frontend (Cloudflare Pages):** https://duewatch-djm.pages.dev
- **Backend (Render):** https://duewatch-api.onrender.com
- **Scheduler (Cloudflare Worker):** `duewatch-scheduler`
- **Repository (public, branch `main`):** https://github.com/aditihundoo/DueWatch.git

## Service Roles

- **Cloudflare Pages:** Static SPA + `/api/*` reverse proxy (`frontend/functions/api/[[path]].ts`). `API_ORIGIN` is stored in the Pages project and points to the Render backend. Optional `PROXY_SHARED_SECRET` (set identically on Pages and Render) lets the proxy sign Cloudflare's `CF-Connecting-IP` for auth rate limiting; the proxy always strips any client-supplied `X-Client-IP`/`X-Client-IP-Signature`/`CF-Connecting-IP` headers first.
- **Cloudflare Worker (`scheduler/`):** Hourly Cron Trigger (`5 * * * *` UTC) calling `POST ${API_ORIGIN}/api/v1/internal/tick`.
- **Render (Free Docker Web Service):** FastAPI backend. Settings: Docker, root directory `backend`, region Singapore, Free plan, health check path `/api/v1/health`. Required env vars: `ENV=production`, `SCHEDULER_SECRET`, `DATABASE_URL` (must start with `postgresql+psycopg://`). Allowed browser origin: set `ALLOWED_ORIGINS=https://duewatch-djm.pages.dev`; if blank, it falls back to the origin of `GOOGLE_REDIRECT_URI` (never request Host or `X-Forwarded-*`). For Google sign-in: `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REDIRECT_URI=https://duewatch-djm.pages.dev/api/v1/auth/google/callback`. Sleeps after 15 min idle (~1 min cold start).
- **Neon Postgres (Free):** Primary database and persistent job queue. Auto-suspends after 5 min idle. Copy the connection string from Neon and use the `postgresql+psycopg://` prefix for `DATABASE_URL` on Render (the backend also normalizes `postgres://` and `postgresql://`, but Render should be configured with the required prefix).
- **GitHub Actions:** CI/CD only — never app cron jobs. It runs backend lint/type checks/tests/audit (including Postgres integration tests), frontend lint/type/tests/build/e2e, scheduler checks, secret scan, and a Docker smoke test of `GET /api/v1/health` on Render's `PORT`.

## Health Check vs. Readiness

- Configure Render's **Health Check Path** to `/api/v1/health`. It performs **no database query**, preventing Render checks from waking Neon or consuming Neon CU-hours.
- Use `GET /api/v1/ready` manually or in post-deploy smoke checks to verify Postgres connectivity (`SELECT 1`).

## Database Migrations

- Alembic owns the schema. Revision `0001_initial_schema` creates all 14 tables, composite ownership foreign keys, confirmation/date validity constraints, and an IANA time-zone trigger on `deadlines`. Revision `0002_email_reminders` adds `users.email_reminders_enabled`, `notifications.attempt_count`/`attempt_started_at`/`next_attempt_at`, the `sending` notification status, and `ix_notifications_email_dispatch`; current head is `0002_email_reminders`.
- Render's Free plan does **not** support pre-deploy commands (paid compute plans only; verified at https://render.com/docs/deploys#pre-deploy-command on 2026-12-24). The backend container therefore runs a bounded Postgres startup wait with retries (so Neon can wake), then `alembic upgrade head`, then Uvicorn; a failed wait or migration exits non-zero and is visible in Render logs. Tune with `STARTUP_DB_CONNECT_TIMEOUT_SECONDS` (default 10s per attempt), `STARTUP_DB_MAX_ATTEMPTS` (default 3), and `STARTUP_DB_RETRY_DELAY_SECONDS` (default 2s).
- Migrations acquire `pg_advisory_xact_lock` inside the migration transaction, so concurrent container starts serialize safely and the lock releases on commit/rollback. This works with Neon's transaction-pooled connections.
- To apply migrations manually (for example locally with `DATABASE_URL` set), run from `backend`:
  ```bat
  uv run --locked alembic upgrade head
  ```
- **Never downgrade Neon or production.** Downgrade/cross-user constraint integration tests run only against an explicit disposable `TEST_DATABASE_URL` whose database name contains `test`; they ignore `DATABASE_URL`.

## Google Sign-In (Phase 1)

- **Google Cloud Console:** Configure an OAuth consent screen (External, Testing mode — 100 test-user cap, scopes `openid email profile`) and an OAuth 2.0 Client ID of type **Web application**.
- **Authorized JavaScript origins:** `http://localhost:5173` (local) and `https://duewatch-djm.pages.dev` (production).
- **Authorized redirect URIs:** `http://localhost:5173/api/v1/auth/google/callback` (local) and `https://duewatch-djm.pages.dev/api/v1/auth/google/callback` (production). Keep `GOOGLE_REDIRECT_URI` identical to the registered browser-facing URL; traffic reaches the backend through the same-origin Pages/Vite `/api` proxy.
- **Secrets:** Set `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, and `GOOGLE_REDIRECT_URI` in Render env vars and local `.env` only. Never commit them or print them in logs.
- **Unconfigured behavior:** The backend still starts and `/api/v1/health` stays `200`; `GET /api/v1/auth/google/start` returns `503` with `{ "code": "google_oauth_not_configured", ... }` and `/callback` redirects to `/?auth_error=google_oauth_not_configured` until all three variables are set.
- **Flow and cookies:** `GET /api/v1/auth/google/start` sets a signed, 10-minute `duewatch_oauth_flow_<state-hash>` cookie per sign-in attempt (`HttpOnly`, `Secure`, `SameSite=Lax`, path `/api/v1/auth/google`) carrying state, nonce, and PKCE verifier, so multiple tabs or repeated clicks do not overwrite each other. The callback reads only the cookie named for the returned `state`, verifies its HMAC/expiry/state, exchanges the code, verifies the Google ID token (RS256 JWKS, issuer, audience, expiry, nonce, verified email), upserts the user without overwriting `time_zone`, rotates the session, and clears only that flow cookie. Callback/auth errors redirect to `/?auth_error=<fixed-code>` for a friendly home-page retry message instead of raw JSON. `duewatch_session` is `HttpOnly`, `Secure`, `SameSite=Lax` (30 days); `duewatch_csrf` is readable by the SPA for the `X-CSRF-Token` header. `POST /api/v1/auth/logout` requires an allowlisted `Origin` (or `Sec-Fetch-Site: same-origin`) plus a matching double-submit CSRF token and revokes only the current session. The allowlisted origin is `ALLOWED_ORIGINS` when set, otherwise the public origin parsed from `GOOGLE_REDIRECT_URI`; the backend host (`Host`/`X-Forwarded-Host`) is never used.
- **Auth rate limits:** Stored in Postgres `rate_limits` keyed by a SHA-256 hash, never a raw IP. Behind the Pages proxy, set the same optional `PROXY_SHARED_SECRET` on Pages and Render: the Pages Function strips client-sent identity headers, then sends Cloudflare's `CF-Connecting-IP` in `X-Client-IP` with an HMAC-SHA256 `X-Client-IP-Signature` (`duewatch-proxy-client-ip-v1:<ip>`). The backend trusts that IP only if the signature verifies in constant time; otherwise, or when the secret is unset, it falls back to the direct peer host so the app still works without the proxy secret.
- **Verify locally (after setting env vars):** `GET http://localhost:5173/api/v1/auth/google/start` redirects to Google; after consent, `/api/v1/me` returns the signed-in profile; sign out clears both cookies and `/api/v1/me` returns `401`.

## Opportunity and Deadline API (Phase 1)

- **Auth and ownership:** All `/api/v1/opportunities`, `/api/v1/dashboard`, `/api/v1/deadlines`, and `/api/v1/documents` routes require a valid session cookie. Every query is scoped by the session user's `user_id`; another user's record returns `404` (`opportunity_not_found`, `deadline_not_found`, or `document_not_found`). Request fields such as `user_id`, `id`, `opportunity_id` on deadline or document payloads, and `utc_instant` are rejected with `422 validation_error`. `PATCH /api/v1/me` updates only the signed-in user's IANA `time_zone` (`422 invalid_time_zone`) and/or account-wide `email_reminders_enabled`.
- **State-change protection:** `POST`, `PATCH`, and `DELETE` (including `PATCH /api/v1/me`) require an allowlisted `Origin` (or `Sec-Fetch-Site: same-origin`) and the double-submit `X-CSRF-Token` matching `duewatch_csrf`.
- **Opportunities:** `GET /api/v1/opportunities` is cursor-paginated (`limit` 1-100, default 20; `cursor`; `include_archived=true` to include archived rows). `POST /api/v1/opportunities` accepts optional `deadlines` (up to 100) and `documents` (up to 200, each optionally linked by `deadline_index` into the request's `deadlines` array) and persists them atomically with the opportunity; validation errors write nothing and database failures roll back. `DELETE /api/v1/opportunities/{id}` archives by setting `archived_at` and is idempotent; it does not hard-delete. `PATCH` accepts `title`, `organisation`, `type`, `status`, `tags`, `notes`, and `source_url`.
- **Dashboard:** `GET /api/v1/dashboard` returns active (non-archived) opportunities with their deadlines in at most two queries (opportunities capped at 200, then one deadline query for that page), with `truncated=true` when more active opportunities exist. Deadlines are ordered by `utc_instant` ascending (unknown instants last). Search, filter, and grouping stay client-side.
- **Deadlines:** `GET /api/v1/opportunities/{id}/deadlines` is cursor-paginated; `POST` creates and `PATCH /api/v1/deadlines/{id}` edits a deadline (`opens`, `early`, `final`, `documents`, `result`), and `DELETE` removes it. Inputs are length-limited and unknown fields are rejected.
- **Documents:** `GET`/`POST /api/v1/opportunities/{id}/documents` list and create checklist items (ordered by `sort_order`, then creation time); `PATCH`/`DELETE /api/v1/documents/{id}` update or remove one. `deadline_id` must reference a deadline on the same owned opportunity (`404 deadline_not_found` otherwise), and `PATCH` may set `deadline_id: null` to unlink.
- **Deadline time rules:** Local fields are stored as supplied, with an optional naive `local_time` (UTC offsets are rejected). `utc_instant` is computed only when `local_year` and a valid IANA `time_zone` are present; otherwise it stays `null` and is never guessed. `state=confirmed` requires both plus a computable instant. Date-only deadlines use `00:00` in the source zone as the conservative cutoff. `Etc/GMT+12` is returned with `requires_time_zone_confirmation=true`.
- **DST handling:** A local time skipped by a spring-forward transition returns `422 deadline_time_nonexistent`. A repeated fall-back local time returns `422 deadline_time_ambiguous` unless `time_disambiguation` is explicitly `earlier` or `later`; later edits that do not change the local date/time/zone preserve the chosen fold.
- **Schema:** These endpoints use the existing `opportunities`, `deadlines`, `documents`, and `users` tables from `0001_initial_schema`; no new migration is required.

## Email Reminders (Phase 2, Brevo HTTPS API)

- **Brevo only, HTTPS API only:** `POST https://api.brevo.com/v3/smtp/email` with the `api-key` header and JSON body (`sender`, `to`, `subject`, `htmlContent`, `textContent`). Never use SMTP. Free plan is 300 combined emails/day, resets daily with no rollover (see `docs/LIMITS.md`; checked 2026-12-28).
- **Configuration:** Set `BREVO_API_KEY`, `BREVO_SENDER_EMAIL`, and optional `BREVO_SENDER_NAME` in Render env vars / local `.env` only; never commit or log them. `EMAIL_SENDING_ENABLED` defaults to `false`; while false, reminder dispatch sends nothing and touches no notification rows, but Settings **Send test email** and the CLI still work. Tune `EMAIL_DAILY_LIMIT` (default/max 300), `EMAIL_MAX_ATTEMPTS`, `EMAIL_RETRY_BASE_SECONDS`, `EMAIL_RETRY_MAX_SECONDS`, `EMAIL_SEND_TIMEOUT_SECONDS`, and `EMAIL_CLAIM_LEASE_SECONDS`.
- **Account switch:** `users.email_reminders_enabled` is account-wide and applies even when no `ReminderRule` is saved; turning it off cancels pending `email` rows without touching `web_push`. Every email includes clear Settings opt-out instructions.
- **Dispatch and retries:** The hourly `reminder_scan` enqueues `email_dispatch` only when `EMAIL_SENDING_ENABLED=true`, after the final scan page. Dispatch claims due `email` rows (`sending` + `attempt_count`/`attempt_started_at`), re-checks live eligibility (confirmed, non-archived, eligible status, not `result`, before cutoff, daytime 09:00-21:00 local, user time zone present), and marks clear temporary failures (HTTP 429/500/502/503) for backoff retry. Timeouts/network errors/408/504 and stale `sending` claims after the lease become terminal `send_outcome_unknown` and are never auto-retried. When email sending is first enabled, backlog rows for a deadline collapse to at most one catch-up stating the actual days left; expired rows are skipped. The shared Postgres `rate_limits` bucket `email_daily` enforces 300/day UTC.
- **Settings test email:** `POST /api/v1/me/test-email` requires session + CSRF, sends only to the signed-in user's own address, works while both switches are off, is per-user rate limited (3 per 10 minutes), and consumes one shared daily quota slot. It cannot accept a recipient from the client.
- **CLI (no database needed):** From `backend` with `BREVO_API_KEY`, `BREVO_SENDER_EMAIL` (and optional `BREVO_SENDER_NAME`) set:
  ```bat
  uv run python -m app.cli.send_test_email
  uv run python -m app.cli.send_test_email --send --to you@example.com
  ```
  The default is a dry run that only validates configuration; output never prints the key, sender, or recipient.
- **Deliverability gate:** Before claiming email is reliable, test real Brevo HTTPS delivery to both Gmail and Outlook inboxes and record Inbox vs. Spam per `docs/SPEC.md`.

## Render Cold Starts

- First request after 15 min idle takes ~30–60 seconds while the container starts.
- The frontend surfaces a calm **"Server waking up"** state when requests take longer than 3 seconds or hit a transient 502/503/504.
- The Pages Function proxy applies an explicit `AbortController` timeout (70 s) so cold starts complete without hanging indefinitely.

## Manual Deployments

**Cloudflare Pages is deployed manually; a git push does not update it.** From `frontend` in Command Prompt:

```bat
npx --yes pnpm@9 build
npx --yes wrangler@4.176.2 pages deploy dist --project-name duewatch --branch main
```

`API_ORIGIN` is already stored in the Pages project. Do not install or migrate to the `cf` CLI; keep using `npx --yes wrangler@4.176.2`.

**The Cloudflare Worker is also deployed manually.** Run from `scheduler` only (running from the repo root tries to create a wrong Worker):

```bat
npx --yes wrangler@4.176.2 deploy
```

The Worker's `API_ORIGIN` var is in `scheduler/wrangler.toml`; store `SCHEDULER_SECRET` as a Worker secret.

## Scheduler Recovery (Cloudflare Worker → `/api/v1/internal/tick`)

- The Worker runs hourly at `05` minutes past the hour (UTC) and calls `POST /api/v1/internal/tick` with its 90 s request timeout. `runTickWithRetry` retries after HTTP `502`, `503`, or `504` with 20 s and 40 s waits.
- Rotate `SCHEDULER_SECRET` in both Render env vars and Cloudflare Worker secrets (from `scheduler`: `npx --yes wrangler@4.176.2 secret put SCHEDULER_SECRET`).
- If a run fails or times out, jobs stay in Postgres and are picked up on the next hourly tick (no lost jobs; missed reminder offsets are suppressed per spec).
- Each tick recovers stale job locks (lease expired), claims due `queued`/`failed` jobs with `FOR UPDATE SKIP LOCKED`, and commits after each job. Fresh locks are never reclaimed, so overlapping or retried ticks do not run the same job twice. Retryable failures back off exponentially; exhausted jobs move to `dead`. Counts stored in `scheduler_runs`: `claimed` (job attempts started), `succeeded`, `failed` (terminal `dead`, including stale-lock exhaustion), `deferred` (failed attempts rescheduled with backoff), and `remaining` (due jobs left for a later tick). Tune with `TICK_BATCH_LIMIT` (default 20), `TICK_SOFT_BUDGET_SECONDS` (45), `TICK_JOB_LEASE_SECONDS` (300; must exceed the soft budget), `TICK_RETRY_BASE_SECONDS` (60), and `TICK_RETRY_MAX_SECONDS` (3600).
- Logs contain HTTP status, aggregate counts, internal job IDs/types, and fixed error codes only — never URLs, emails, names, secrets, or page text.

## Deployment Checklist

1. **Neon:** Create a free Postgres project (no card). Copy the connection string and prefix it with `postgresql+psycopg://` for Render's `DATABASE_URL`.
2. **Render:** Create a Free Docker Web Service from the repository with root directory `backend`, region Singapore, health check path `/api/v1/health`, and env vars `ENV=production`, `SCHEDULER_SECRET`, `DATABASE_URL`, `ALLOWED_ORIGINS=https://duewatch-djm.pages.dev`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REDIRECT_URI=https://duewatch-djm.pages.dev/api/v1/auth/google/callback`. Optionally set `PROXY_SHARED_SECRET` to the same random value as Pages. For email reminders, set `BREVO_API_KEY`, `BREVO_SENDER_EMAIL`, optional `BREVO_SENDER_NAME`, and keep `EMAIL_SENDING_ENABLED=false` until you are ready to send (test via Settings first). Each container start waits for Postgres with bounded retries, runs `alembic upgrade head`, then starts Uvicorn (Free plan pre-deploy commands are paid-only).
3. **Cloudflare Pages:** Create the `duewatch` project and set `API_ORIGIN` to the Render origin (https://duewatch-api.onrender.com). For per-client auth rate limits, also set `PROXY_SHARED_SECRET` to the same secret as Render. Deploy manually from `frontend` with the commands above.
4. **Cloudflare Worker (`scheduler/`):** Deploy from `scheduler` with the command above; confirm `API_ORIGIN` in `scheduler/wrangler.toml` and set `SCHEDULER_SECRET` with `npx --yes wrangler@4.176.2 secret put SCHEDULER_SECRET`.
5. **Verify:**
   - `GET https://duewatch-djm.pages.dev/api/v1/health` → `200` (check Neon stays suspended).
   - `GET https://duewatch-djm.pages.dev/api/v1/ready` → `200` with `{"status":"ok","db":"ok"}`.
   - `GET https://duewatch-djm.pages.dev/api/v1/me` → `401` signed out; `GET https://duewatch-djm.pages.dev/api/v1/auth/google/start` → `302` to Google when configured (or `503 google_oauth_not_configured` when variables are blank).
   - `POST https://duewatch-api.onrender.com/api/v1/internal/tick` without a secret → `401`; with the configured secret → `200` with aggregate counts (job queue processing is active; `scheduler_runs` records each tick).
   - Confirm manual trigger of `duewatch-scheduler` succeeds.
