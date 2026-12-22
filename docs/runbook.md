# DueWatch Runbook

Operational notes for the free-tier deployment. Keep updated as phases ship.

## Service Roles
- **Cloudflare Pages:** Static SPA + `/api/*` reverse proxy (`frontend/functions/api/[[path]].ts`).
- **Cloudflare Worker (`scheduler/`):** Hourly Cron Trigger (`5 * * * *` UTC) calling `POST ${API_ORIGIN}/api/v1/internal/tick`.
- **Render (Free Docker Web Service):** FastAPI backend. Sleeps after 15 min idle (~1 min cold start).
- **Neon Postgres (Free):** Primary database and persistent job queue. Auto-suspends after 5 min idle.
- **GitHub Actions:** CI/CD only — never app cron jobs.

## Health Check vs. Readiness
- Configure Render's **Health Check Path** to `/api/v1/health`. It performs **no database query**, preventing Render checks from waking Neon or consuming Neon CU-hours.
- Use `GET /api/v1/ready` manually or in post-deploy smoke checks to verify Postgres connectivity (`SELECT 1`).

## Render Cold Starts
- First request after 15 min idle takes ~30–60 seconds while the container starts.
- The frontend surfaces a calm **"Server waking up"** state when requests take longer than 3 seconds or hit a transient 502/503/504.
- The Pages Function proxy applies an explicit `AbortController` timeout (70 s) so cold starts complete without hanging indefinitely.

## Scheduler Recovery (Cloudflare Worker → `/api/v1/internal/tick`)
- Rotate `SCHEDULER_SECRET` in both Render env vars and Cloudflare Worker secrets (`wrangler secret put SCHEDULER_SECRET`).
- If a run fails or times out, jobs stay in Postgres and are picked up on the next hourly tick (no lost jobs; missed reminder offsets are suppressed per spec).
- Logs contain HTTP status and aggregate counts only — never URLs, emails, names, or page text.

## Deployment Checklist (Phase 0)
1. **Neon:** Create project (free tier, no card), copy pooled or direct `DATABASE_URL` (`postgresql+psycopg://...`).
2. **Render:** Create Web Service from GitHub repo (`backend/Dockerfile`, root dir `backend`, free plan, no card). Set `DATABASE_URL`, `SCHEDULER_SECRET`, `ENV=production`, `APP_NAME=DueWatch`. Set Health Check Path to `/api/v1/health`.
3. **Cloudflare Pages:** Connect GitHub repo, root dir `frontend`, build command `pnpm build`, output dir `dist`. Set env var `API_ORIGIN=https://<render-service>.onrender.com`.
4. **Cloudflare Worker (`scheduler/`):** Deploy via `wrangler deploy`, set `API_ORIGIN` var and `SCHEDULER_SECRET` secret via `wrangler secret put SCHEDULER_SECRET`.
5. **Verify:**
   - `GET https://<pages>.pages.dev/api/v1/health` → `200` (check Neon stays suspended).
   - `GET https://<pages>.pages.dev/api/v1/ready` → `200` with `db: "ok"`.
   - `POST https://<render>.onrender.com/api/v1/internal/tick` without secret → `401`; with secret → `200` zero counts.
   - Confirm manual trigger of the Cloudflare Worker succeeds.
