# ADR 0001: Zero-Cost Stack and Hosting

- **Status:** Accepted
- **Date:** 2026-12-22

## Context
DueWatch must run at **$0 total cost** with no credit card required on any core service, support Python parsing/extraction cleanly, and remain maintainable as a single-developer production product.

## Decision
- **Frontend:** React + TypeScript (strict) + Vite + Tailwind + TanStack Query + React Router on **Cloudflare Pages**, with a Pages Function forwarding `/api/*` to the backend so auth cookies are first-party (no CORS needed).
- **Backend:** Python 3.12 + FastAPI + Pydantic v2 + SQLAlchemy 2 + Alembic in Docker on **Render Free** (accepting 15-min spin-down and ~1-min cold start).
- **Database & Queue:** **Neon Postgres** free tier (1 GB storage, 100 CU-hrs/mo, fixed 5-min autosuspend), doubling as the persistent job queue (no Redis).

## Alternatives Rejected
- **Render Postgres:** Free instances expire after 30 days.
- **Redis / external queue:** Adds paid service or extra account/card risk when Postgres `FOR UPDATE SKIP LOCKED` handles our volume reliably.
- **Server-rendered full-stack framework:** Unnecessary complexity for an authenticated dashboard SPA.
