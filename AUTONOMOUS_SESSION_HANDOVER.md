# Autonomous session handover

Read this first, then `AUTONOMOUS_PRODUCT_IMPROVEMENT_LOG.md` (same folder) for the audit, backlog and cycle history. Do not redo the audit.

## Where things stand
- **Branch:** `improve/autonomous-pass` in both repos, pushed to `origin`. Local `main` also holds the checkpoint commits but `origin/main` does not: pushing to `main` was refused by the session's permission guard. Merge the branch into `main` once reviewed.
- **Backend head:** see `git log -1` on the branch (last cycle commit `434507f`, then a docs commit for these files).
- **Frontend head:** `2c5b3ca`.
- **Uncommitted by design:** `academic-ai-backend/AUDAXITY_LECTURE_AUDIO_TEST.md` (never commit it).
- **Open decision for the user:** delete the accidental draft lecture "dup test" (`73942353-4302-4e27-8a16-7098408d17df`, DEMO-COA-PHY)? See cycle 3 in the log.

## Exact next action
Backlog 2a: review authorization on every POST/PUT/PATCH/DELETE route (list them with the route walker below). For each, confirm it calls `CourseService.get_course` (teacher-owner), `get_course_for_user` (enrolled/owner), `authorize_note`, an institution permission check, or an owner check on the user's own record. Fix and test any gap. Then walk the teacher journey in the browser (backlog 4).

## How to work here
- **Start the stack:** PostgreSQL in Docker (`docker-compose.dev.yml`, port 5433). Backend: `uv run uvicorn app.main:app --host 127.0.0.1 --port 8000` from `academic-ai-backend` (no `--reload`: **restart it after every backend change before a live check**, a lesson from cycle 3). Frontend: `npm run dev` in `academic-ai-frontend` (port 5173).
- **Tests:** backend `uv run --with pytest python -m pytest -q` (expect 1 known failure, `test_lecture_voice`, missing `soundfile`). Frontend: `npx tsc --noEmit` and `npm run build`; there is no frontend test suite.
- **Demo sign-in for API checks:** read `DEMO_PASSWORD` from `scripts/seed_demo.py` in code; never print or write it. Accounts: `faculty@demo-coaching.example` (teacher of DEMO-COA-PHY), `aspirant1..5@demo-coaching.example` (students), `professor@`, `registrar@`, `undergrad1..5@demo-college.example`, `teacher@`, `principal@`, `student1..5@demo-school.example`.
- **Route walker:** FastAPI here wraps included routers in `_IncludedRouter`; recurse through `route.original_router.routes` to list every `APIRoute` (194 routes).
- **Live checks that would create data** (lectures, plans, materials) go to a throwaway database: create one with a separate name via SQLAlchemy on the `postgres` maintenance DB, run `alembic upgrade head` with `DATABASE_URL` overridden, and drop it afterwards. Never reset, truncate or reseed the real database.
- **Commit style:** `fix:`, `feat:`, `ui:`, `test:`, `docs:` prefixes; end messages with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Run a secret scan before committing.
