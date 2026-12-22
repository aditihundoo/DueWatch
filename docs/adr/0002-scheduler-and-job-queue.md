# ADR 0002: Cloudflare Worker Scheduler and Resumable Job Queue

- **Status:** Accepted
- **Date:** 2026-12-22

## Context
GitHub Actions disables scheduled workflows in public repositories after 60 days without commits and is prone to queue delays; it also blurs CI/CD with runtime operations. Meanwhile, Render free services sleep after 15 min idle and Neon scales to zero after 5 min idle.

## Decision
- **GitHub Actions is strictly for CI/CD** (lint, type check, test, build, scan).
- A minimal **Cloudflare Worker with an hourly Cron Trigger** (`5 * * * *` UTC) calls `POST /api/v1/internal/tick` on Render with a shared secret (`X-Scheduler-Secret`, constant-time comparison).
- The endpoint processes a **small, resumable, idempotent batch** from the Postgres `jobs` table (`FOR UPDATE SKIP LOCKED`, stale-lock recovery, commit per job).
- **User-initiated extraction and manual "check now"** persist a job row first and execute immediately via a FastAPI background task; the hourly tick retries them if the container restarts or the task fails.
- Hourly frequency keeps both Render (~186–248 hrs/mo vs 750) and Neon (~19–22 CU-hrs/mo vs 100) well within free quotas.

## Alternatives Rejected
- **GitHub Actions cron:** Disabled silently after 60 days of repo inactivity; mixes CI/CD and app runtime.
- **15-minute keep-alive pings:** Prevents Render from sleeping and consumes nearly all 750 free instance hours/month, leaving zero headroom.
