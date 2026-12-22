# DueWatch

Zero-cost deadline and application tracker with page-change monitoring.

> **Status:** Phase 0 (Foundations) — local scaffold complete; auth, tracking, reminders, extraction, and monitoring come in Phases 1–5.

## Architecture (Phase 0)

- **`frontend/`** — React + TypeScript + Vite + Tailwind SPA hosted on Cloudflare Pages, with a same-origin Pages Function proxy at `functions/api/[[path]].ts` forwarding `/api/*` to the backend.
- **`backend/`** — Python 3.12 + FastAPI + Pydantic v2 + SQLAlchemy 2 + Alembic (Dockerized on Render free tier).
  - `GET /api/v1/health` — liveness check (never touches Postgres, so Render health checks do not wake Neon).
  - `GET /api/v1/ready` — readiness check (`SELECT 1` against Postgres).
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

See [AGENTS.md](AGENTS.md), [docs/SPEC.md](docs/SPEC.md), [docs/LIMITS.md](docs/LIMITS.md), and [docs/runbook.md](docs/runbook.md).
