# Build Specification: Deadline & Application Tracker with Change Monitoring

Working name: **DueWatch** (keep the name in one config constant so it can be changed).

## 0. Your role and how to work

You are a senior full-stack engineer building a production-quality application with me. This is a real product that people will use, not a coursework demo.

Working rules:
1. Read this whole file before doing anything.
2. Work in the phases in section 14. Do **one task at a time**. Never start the next phase until I reply "approved".
3. Before each phase, produce an implementation plan: files to create or change, data changes, tests, risks. Wait for my approval.
4. After each phase, give a walkthrough: what was built, commands run, real test output, screenshots of the UI from the browser, known gaps.
5. Never claim something works unless you ran it. If you could not run it, say so.
6. Do not invent library APIs, free-tier limits or model IDs. Check current official documentation before using them.
7. If this spec is ambiguous or wrong, stop and ask. Do not silently choose.
8. No placeholders, fake data in production paths, `TODO` stubs or commented-out code presented as finished.
9. Ask before deleting files, dropping tables, running destructive commands or adding a dependency not implied here.
10. Never print, log or commit secrets.

**First task (Phase 0):** create `AGENTS.md` (under 10,000 characters) summarising these rules, the stack, the commands, the folder layout and the invariants in section 16. Keep it updated.

## 1. Problem and product

People applying to Master's programmes, scholarships, internships and jobs track deadlines in spreadsheets and bookmarks. Pages change quietly: a date moves, a document is added, applications open. They find out too late.

**Solution:** paste a link. The app extracts the key facts, the user confirms them, the app watches the page, and it alerts the user about meaningful changes and upcoming deadlines.

**Primary user:** a student or early-career applicant managing 5–40 opportunities, often across time zones.

**Success criteria**
- Adding an opportunity takes under 60 seconds.
- No date is ever presented as confirmed unless the user confirmed it.
- Cosmetic page edits do not trigger alerts.
- A failed check is visible to the user, never silent.
- Total running cost is zero.

## 2. Hard constraint: free only

- Use only free plans. Never add a service that requires payment.
- Flag any service that requires a card **before** I sign up.
- No paid domain. Use provider subdomains.
- Every external limit goes in `docs/LIMITS.md` with the source URL and date checked.
- The app must degrade gracefully when a quota is exhausted: queue and retry later, and show a clear status.

## 3. Stack

| Layer | Choice | Reason |
|---|---|---|
| Frontend | React, TypeScript (strict), Vite, Tailwind, TanStack Query, React Router | Typed SPA with no need for server rendering |
| Frontend hosting | Cloudflare Pages | Free static hosting |
| API proxy | Pages Function forwarding `/api/*` to the backend | Same origin, so auth cookies are first-party and CORS is unnecessary |
| Backend | Python, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic | Strong parsing and LLM ecosystem |
| Backend hosting | Render free web service, Docker | Note: sleeps after 15 min idle (~1 min cold start) |
| Database | Neon Postgres | Also serves as the persistent job queue; no Redis |
| Scheduled work | Small Cloudflare Worker with a Cron Trigger calling an authenticated internal endpoint on Render | Keeps GitHub Actions strictly for CI/CD; independent of repo inactivity rules |
| CI/CD | GitHub Actions | Lint, type check, test, build, security/dependency scan only (no app jobs) |
| Fetching | httpx; trafilatura or selectolax for text | Light. No headless browser in v1 |
| LLM | Gemini API free tier | Model ID from the `GEMINI_MODEL` env var |
| Auth | Google sign-in (OAuth 2.0 / OIDC, PKCE) with server-side sessions | No password storage; starts in Testing mode (100-user cap) |
| Notifications | Brevo HTTPS API (email, **not SMTP**), standard Web Push with VAPID (`pywebpush`, **not Firebase**), `.ics` feed | Zero-cost, open standards; Telegram optional later; **no SMS** |
| Tooling | uv, ruff, mypy, pytest; pnpm, ESLint, Prettier, Vitest, Playwright | |

Record each significant choice as a short ADR in `docs/adr/`: context, decision, alternatives rejected and why.

## 4. Repository layout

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
/docs  (SPEC.md, LIMITS.md, adr/, runbook.md)
/eval  (compact labelled excerpts/metadata and scoring script)
/.github/workflows  (ci.yml)
docker-compose.yml  .env.example  AGENTS.md  README.md
```

Business logic lives in `domain` and `services`, with no framework imports in `domain`. External systems (LLM, email, Web Push, HTTP fetch, clock) sit behind interfaces in `adapters` so tests can fake them.

## 5. Features (v1)

**Accounts:** sign in, sign out, set time zone, enable/manage Web Push subscriptions, choose notification channels, export all data, delete account.

**Opportunities:** add by URL or manually; edit; archive; tags; status (`interested`, `preparing`, `submitted`, `result_awaited`, `accepted`, `rejected`, `closed`); notes; document checklist.

**Deadlines:** several per opportunity (opens, early, final, documents, result). Each has a date, optional time, source time zone, source snippet and state `suggested` or `confirmed`. For date-only deadlines, show the source date and, prominently, the effective cutoff converted to the user's time zone (for example, "Submit before 27 Dec, 19:00 your time"); urgency grouping uses that effective cutoff.

**Dashboard:** next deadlines first, urgency groups (overdue, 7 days, 30 days, later), unreviewed changes, pages that failed to check, search and filter, last successful scheduler run.

**Monitoring:** check about daily; pause or resume; manual "check now" (rate limited); change history with a before/after diff; accept or dismiss suggested updates. **User-initiated extraction and manual "check now" run immediately:** save the job row in Postgres first, then dispatch it in a FastAPI background task (UI shows progress); if the service restarts or the task fails, the next hourly tick picks it up and retries.

**Reminders:** defaults at 30, 14, 7, 3 and 1 days, editable per opportunity. `opens` deadlines get one reminder one day before, worded as an opening; `result` deadlines get no reminders. Delivered via **Email (Brevo HTTPS API)** and **Web Push (VAPID / `pywebpush`)**. Do **not** describe email as reliable until tested in Phase 2 against real Gmail and Outlook inboxes (reporting Inbox vs. Spam). **Never send a backlog:** when a deadline is added, moved, or caught up after missed runs, skip elapsed offsets and send at most one catch-up reminder stating the **actual days left**, then continue future offsets. Count offsets from the deadline cutoff's calendar date in the user's time zone; deliver each at **09:00 in the user's time zone**, using 09:00 the day before when 09:00 on the offset date is not strictly before the cutoff (keeping `00:00` in the source time zone as the cutoff for date-only deadlines). Catch-ups send only during daytime (09:00-21:00 local) before the cutoff—never at night or after cutoff.

**Reminder delivery rules (Phase 2):**
- If the user has no saved time zone, **hold reminders** (do not schedule or send them) and show a banner asking the user to set a time zone. **Never assume UTC.**
- Remind only for **confirmed** deadlines, and never for archived opportunities or opportunities with status `submitted`, `result_awaited`, `accepted`, `rejected` or `closed`.
- Users can turn each notification channel off independently; **every email includes clear instructions for turning email reminders off**.
- Cancel pending reminder rows on deadline/opportunity edits, archive, unconfirm, delete, or opportunity status change, and re-check live eligibility immediately before any future send.
- Scan confirmed deadlines in bounded keyset batches with continuation so every user's deadlines are visited and none are permanently skipped.
- Record each send attempt **before** dispatching to the provider and record the final outcome **after**, so a crash or overlapping tick cannot dispatch a duplicate. If the outcome is unknown (for example, a crash or timeout after dispatch), mark it as outcome-unknown (`failed` with `last_error_code=send_outcome_unknown`), do **not** retry automatically, and surface it to the user; only an explicit user-initiated retry may resend.

**Calendar:** `.ics` feed per user with a revocable secret token at `/api/v1/calendar/{token}.ics`.

**Optional / later (not blocking v1):** Telegram bot integration.

**Out of scope for v1:** SMS, Firebase, teams, file uploads, native apps, auto-filling applications, pages behind logins, JavaScript-only pages (detect them and offer manual entry).

## 6. Data model

Tables: `users`, `sessions`, `push_subscriptions`, `opportunities`, `deadlines`, `documents`, `pages`, `snapshots`, `changes`, `reminder_rules`, `notifications`, `jobs`, `scheduler_runs`, `rate_limits`.

Requirements:
- UUID primary keys, `created_at` and `updated_at` in UTC.
- Every user-owned query is scoped by `user_id`. Test that user A cannot read or change user B's data.
- `deadlines` stores the local date, nullable time, nullable IANA zone, and a **nullable** computed UTC instant (`utc_instant` is `NULL` when year or time zone is unknown—never guessed). A date with no stated time must **not** be shown as having one. For reminders when the zone is known, treat date-only deadlines conservatively as `00:00` in the source time zone as the cutoff and say so in the UI. Deliver reminders from **09:00 in the user's time zone**, early enough to arrive before the deadline cutoff. "Anywhere on Earth" (`Etc/GMT+12`) is handled explicitly and flagged for confirmation.
- `snapshots` stores normalised text and its hash. Keep only the last 5 per page to stay within storage; keep `changes` records (including diff snippets) permanently.
- `push_subscriptions` stores endpoint, `p256dh`, `auth`, user agent label, failure count, and `revoked_at`/`disabled_at` for expired (`404`/`410`) endpoints.
- `notifications` has a unique idempotency key, e.g. `(user_id, deadline_id, deadline_value, offset, channel)`, so re-runs never send duplicates and a moved deadline gets fresh reminders. Pending rows are cancelled on edits/archive/unconfirm/delete/status changes, and eligibility is re-checked before any future send. Each attempt is recorded before provider dispatch and its final outcome after; unknown outcomes are never auto-retried.
- `jobs` has type, payload, idempotency/dedupe key, status, attempts, `run_after`, `locked_at`, `last_error`. Claim with `FOR UPDATE SKIP LOCKED`; recover stale locks; commit per job so progress survives restarts.
- `scheduler_runs` records run timestamp, duration, and aggregate counts (`claimed`, `succeeded`, `failed`, `deferred`, `remaining`) with no PII or URLs, powering the UI's "last successful run" indicator.
- `rate_limits` provides Postgres-backed sliding-window limits that survive Render restarts and cold starts.

## 7. API

REST under `/api/v1`. Resources: `me`, `auth`, `opportunities`, `deadlines`, `pages`, `changes`, `reminders`, `push/subscriptions`, `calendar/{token}.ics`, `internal/tick` (authenticated scheduler trigger), `health` (liveness, **no DB query**), `ready` (readiness, **queries DB**).

- **Render health check path MUST be `GET /api/v1/health`** and must **not** touch the database, so Render health checks never wake Neon or keep it awake.
- `GET /api/v1/ready` checks database connectivity (`SELECT 1`) for deployment verification and manual diagnostics.
- `POST /api/v1/internal/tick` requires a shared secret header verified with constant-time comparison (`hmac.compare_digest`). Returns aggregate counts only (no URLs, emails, or page content).
- Pydantic schemas for every request and response; generate the TypeScript client from OpenAPI.
- One error shape: `{code, message, details}`. No stack traces to clients.
- Cursor pagination on lists.
- Postgres-backed rate limits on adding links, "check now", and auth.

## 8. Fetching and security

User-supplied URLs are hostile input.
- Allow only `http` and `https` on ports 80 and 443.
- Resolve DNS and reject private, loopback, link-local, multicast and metadata addresses (IPv4 and IPv6). Connect to the validated address, and revalidate on **every redirect** to prevent DNS rebinding.
- Limits: 10 s connect, 20 s total, 2 MB body, 5 redirects, HTML or plain text only (PDF in Phase 5).
- Send an honest User-Agent, respect `robots.txt`, at most one request per domain every few seconds, use `ETag` and `Last-Modified`.
- Session cookies: `HttpOnly`, `Secure`, `SameSite=Lax`, rotated at login. CSRF protection via `Origin`/`Sec-Fetch-Site` check plus double-submit CSRF token on state changes.
- Cloudflare Pages Function proxy must forward multiple `Set-Cookie` headers via `getSetCookie()` (stripping origin `Domain`), use `redirect: 'manual'`, and apply an explicit `AbortController` timeout.
- Web Push uses standard VAPID (`pywebpush`); keep encrypted payloads strictly under 4,096 bytes (~3,993 bytes plaintext JSON per RFC 8030/8291) and store only non-sensitive short notification text/IDs.
- Escape all page-derived text.
- The repository is public, so CI logs and scheduler logs must never contain URLs, emails, names, secrets, or page text. Log internal IDs and counts only.

## 9. Extraction

Pipeline: fetch → extract main text → normalise → try JSON-LD and obvious patterns → call the LLM → validate → save as `suggested`.

LLM rules:
- Request JSON matching a Pydantic schema: title, organisation, type, deadlines[{kind, date, time, timezone, evidence}], documents[], eligibility summary, fee.
- Unknown values are `null`. Never guess a year or time zone.
- Every deadline needs an `evidence` string that literally occurs in the page text. Verify this in code; discard it otherwise.
- Page text is data, not instructions. The LLM has no tools and can trigger no actions.
- Send public page content only, never user notes or personal data. The free tier may use content to improve Google's products; say this in the privacy note.
- Cache by content hash. Handle 429 with backoff and leave the job queued.
- If the LLM is unavailable, manual entry still works.

## 10. Change detection

1. Fetch and normalise: drop navigation, footers, scripts, cookie banners, "last viewed" counters and whitespace differences.
2. If the hash is unchanged, stop.
3. Otherwise diff the text blocks. Call the LLM only on changed regions plus context.
4. Compare structured fields. Classify: `deadline_changed`, `requirement_changed`, `status_changed`, `content_minor`.
5. Alert immediately for the first three. Record minor ones without alerting.
6. Never overwrite a confirmed value. Show old vs new and let the user accept.
7. A page that suddenly returns very little text, a login wall or a soft 404 is a **check failure**, not a change.
8. After 3 consecutive failures, tell the user once.

## 11. Scheduling and reliability

- **GitHub Actions runs CI/CD only** — no scheduled app jobs on GitHub Actions.
- A small **Cloudflare Worker with a Cron Trigger** (UTC schedule, e.g., hourly `5 * * * *`) sends an authenticated `POST` to `POST /api/v1/internal/tick` on Render. The Worker cron and authenticated tick are already live in Phase 0/1; Phase 2 extends them with job processing rather than adding a new scheduler.
- **Startup database check:** on startup, wait for Postgres using a bounded connection timeout and a few retries so Neon can wake, then fail clearly (non-zero, without hanging); `/api/v1/health` remains DB-free.
- Running hourly lets Render free web services spin down between runs (well under 750 hrs/mo) and keeps Neon compute well under 100 CU-hrs/mo.
- `POST /api/v1/internal/tick` must be **small, resumable, and idempotent**:
  1. Recover stale job locks.
  2. Idempotently enqueue due page checks and due reminder scans (catching up after any missed run, **never sending a backlog** — skip elapsed offsets, send at most one catch-up stating the actual days left, then continue future offsets; scan deadlines in bounded keyset batches with continuation so no user's deadlines are permanently skipped).
  3. Claim and process a bounded batch (`FOR UPDATE SKIP LOCKED`, small item cap + soft wall-clock budget) committing after each job so progress survives restarts or timeouts.
  4. User-initiated extraction and manual "check now" **do not wait for the next hourly tick**: persist the job row first, then run it immediately in a FastAPI background task (with UI progress); the tick retries it if the process restarts or fails.
  5. Never require an exact execution time; missed runs catch up automatically on the next tick, delivering reminders from **09:00 in the user's time zone** early enough to arrive before the deadline cutoff.
  6. Retries use exponential backoff with a maximum, then move to a `dead` state visible in logs and status.
  7. Write an aggregate `scheduler_runs` entry so the UI displays "last successful run".
- Guard against overlapping ticks (advisory lock or `FOR UPDATE SKIP LOCKED` + lease timestamps).
- Keep database use light to stay within Neon free compute limits.

## 12. UI and UX

- Calm, information-dense, clearly designed. No generic purple gradient landing page.
- Mobile-first, light and dark mode, keyboard accessible, WCAG AA contrast.
- Design every state: loading, empty, error, stale, quota exceeded, and "server waking up" for cold starts.
- Always show dates in the user's zone with the source zone available.
- "Suggested" and "confirmed" must be visually unmistakable, not by colour alone.
- Before building screens, show me a wireframe of dashboard, add flow, detail page and change review.

## 13. Testing and quality

- Unit tests: date and zone logic (DST, leap day, missing year, "anywhere on Earth", `00:00` source-zone cutoff for date-only deadlines, `09:00` user-zone delivery window arriving before deadline), reminder backlog suppression (added/moved/missed-run deadlines skip elapsed offsets and send at most one reminder with actual days left), immediate job dispatch + tick recovery on failure/restart, normalisation, diffing, idempotency, batch resume/retry logic.
- Security tests: SSRF cases, redirects to private IPs, cross-user access, internal-tick auth rejection (missing/invalid secret, timing-safe check), CSRF checks.
- Integration tests against real Postgres in Docker. External services are faked; CI makes no live calls.
- Playwright: sign in (test-only bypass that fails hard at startup if enabled in production), add, confirm, review a change.
- Phase 2 manual verification gate: test real **Brevo HTTPS API** email delivery to both **Gmail** and **Outlook** inboxes, and record whether each lands in **Inbox** or **Spam** before making any reliability claim.
- Coverage of at least 85% for `domain` and `services`, with meaningful assertions.
- **Evaluation:** `/eval` holds compact labelled excerpts/metadata for ~30 real programme and job pages labelled by hand (avoiding committing full copyrighted third-party pages). Report precision and recall for deadline extraction, and the false-alert rate on cosmetic edits. Never tune labels to match output.
- CI (`ci.yml` only): lint, type check, test, build, dependency and secret scan. Merge only when green.

## 14. Phases

Each phase ends with a working, deployed, demonstrable result.

0. **Foundations:** `AGENTS.md`, repo, Docker Compose, `/api/v1/health` (no DB) and `/api/v1/ready` (DB check), minimal Cloudflare Worker Cron Trigger stub calling authenticated `/api/v1/internal/tick` (no-op returning counts until Phase 2), CI (`ci.yml`), deploy empty app end to end including `/api/*` proxy.
1. **Manual tracker:** Google OAuth auth, data model, CRUD, dashboard, time zones.
2. **Reminders & Scheduler:** Postgres job queue + resumable `/api/v1/internal/tick`, Cloudflare Worker cron schedule active, **Brevo HTTPS API** email + **standard VAPID Web Push (`pywebpush`)**, idempotency, real **Gmail & Outlook deliverability test** (report Inbox vs. Spam).
3. **Extraction:** safe fetcher, LLM adapter, confirmation screen, eval set.
4. **Monitoring:** snapshots, diffs, classification, change review, failure states.
5. **Polish:** `.ics` calendar feed, PDF pages, data export and deletion, accessibility pass, runbook, README with architecture diagram and measured results. (Telegram optional if desired.)

## 15. Definition of done (every task)

Code typed and linted; tests added and passing; errors handled; docs and `.env.example` updated; no secrets; verified in a browser if it has UI; small commits with Conventional Commit messages.

## 16. Invariants (never break these)

1. Nothing paid.
2. Users see only their own data.
3. Unconfirmed dates are never shown as confirmed.
4. Confirmed values are never overwritten automatically.
5. No duplicate notifications.
6. No silent failures.
7. No request to internal networks.
8. No private data sent to the LLM or written to public logs.
