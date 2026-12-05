# Autonomous session handover

Read this first, then `AUTONOMOUS_PRODUCT_IMPROVEMENT_LOG.md` (same folder) for the audit, backlog and cycle history. Do not redo the audit.

## Where things stand
- **Branch:** `improve/autonomous-pass` in both repos, pushed to `origin`. Local `main` also holds the checkpoint commits but `origin/main` does not: pushing to `main` was refused by the session's permission guard. Merge the branch into `main` once reviewed.
- **Backend head:** see `git log -1` on the branch (last cycle commit `434507f`, then a docs commit for these files).
- **Frontend head:** `2c5b3ca`.
- **Uncommitted by design:** `academic-ai-backend/AUDAXITY_LECTURE_AUDIO_TEST.md` (never commit it).
- **Decided:** the accidental draft lecture "dup test" (`73942353-…`, DEMO-COA-PHY) stays; do not delete it.
- **Push to `main`** is refused by the permission guard even when the user asks; it needs a permission rule in the user's Claude Code settings.

## Exact next action
Backlog 4: walk the teacher journey in the browser — syllabus upload and parse, plan proposal and approval, a class's materials (open the generated PDF and PPTX), lecture recording. Anything that generates data runs against a throwaway database (see below), not the demo database. Write-endpoint authorization was reviewed in cycle 4 and is done.

## How to work here
- **Start the stack:** PostgreSQL in Docker (`docker-compose.dev.yml`, port 5433). Backend: `uv run uvicorn app.main:app --host 127.0.0.1 --port 8000` from `academic-ai-backend` (no `--reload`: **restart it after every backend change before a live check**, a lesson from cycle 3). Frontend: `npm run dev` in `academic-ai-frontend` (port 5173).
- **Tests:** backend `uv run --with pytest python -m pytest -q` (expect 1 known failure, `test_lecture_voice`, missing `soundfile`). Frontend: `npx tsc --noEmit` and `npm run build`; there is no frontend test suite.
- **Demo sign-in for API checks:** read `DEMO_PASSWORD` from `scripts/seed_demo.py` in code; never print or write it. Accounts: `faculty@demo-coaching.example` (teacher of DEMO-COA-PHY), `aspirant1..5@demo-coaching.example` (students), `professor@`, `registrar@`, `undergrad1..5@demo-college.example`, `teacher@`, `principal@`, `student1..5@demo-school.example`.
- **Route walker:** FastAPI here wraps included routers in `_IncludedRouter`; recurse through `route.original_router.routes` to list every `APIRoute` (194 routes).
- **Live checks that would create data** (lectures, plans, materials) go to a throwaway database: create one with a separate name via SQLAlchemy on the `postgres` maintenance DB, run `alembic upgrade head` with `DATABASE_URL` overridden, and drop it afterwards. Never reset, truncate or reseed the real database.
- **Commit style:** `fix:`, `feat:`, `ui:`, `test:`, `docs:` prefixes; end messages with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Run a secret scan before committing.
