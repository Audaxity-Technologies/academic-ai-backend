# Autonomous session handover

Read this first, then `AUTONOMOUS_PRODUCT_IMPROVEMENT_LOG.md` (same folder) for the audit, backlog and cycle history. Do not redo the audit.

## Where things stand
- **Branch:** `improve/autonomous-pass` in both repos, pushed to `origin`. Local `main` also holds the checkpoint commits but `origin/main` does not: pushing to `main` was refused by the session's permission guard. Merge the branch into `main` once reviewed.
- **Backend head:** see `git log -1` on the branch (last cycle commit `4ab2bd1`, then a docs commit for these files).
- **Frontend head:** `eb2a741`.
- **Current mission:** the user's frontend ownership brief (every page, every role, verified in the browser, one issue per commit). Cycles 15–24 in the log are that pass so far; its "Found, not fixed yet" list is the queue.
- **AI providers (2026-12-06):** Gemini over quota; Groq near its daily token limit (rolling 24 h, recovers gradually); Ollama not running. Large AI jobs (alignment, notes, slides) fail until Groq recovers. Small calls still work.
- **Uncommitted by design:** `academic-ai-backend/AUDAXITY_LECTURE_AUDIO_TEST.md` (never commit it).
- **Decided:** the accidental draft lecture "dup test" (`73942353-…`, DEMO-COA-PHY) stays; do not delete it.
- **Push to `main`** is refused by the permission guard even when the user asks; it needs a permission rule in the user's Claude Code settings.

## Exact next action
Continue the frontend pass from the log's "Found, not fixed yet" list: first the lecture numbering mismatch between teacher and student (give lectures a stable sequence from the backend, or number only approved lectures for both), then walk the teacher workflows that write data — prepare and record a lecture, edit notes, enrol students, propose and edit a plan — on a throwaway database. Backlog 3 (background lecture processing, `class_material_service.py` pattern) is still the largest reliability item; once Groq has capacity, re-check recording a lecture and a successful study-companion answer. The throwaway database was dropped at the end of the session.

## How to work here
- **Start the stack:** PostgreSQL in Docker (`docker-compose.dev.yml`, port 5433). Backend: `uv run uvicorn app.main:app --host 127.0.0.1 --port 8000` from `academic-ai-backend` (no `--reload`: **restart it after every backend change before a live check**, a lesson from cycle 3). Frontend: `npm run dev` in `academic-ai-frontend` (port 5173).
- **Tests:** backend `uv run --with pytest python -m pytest -q` (expect 1 known failure, `test_lecture_voice`, missing `soundfile`). Frontend: `npm test` (Vitest, 13 tests), `npx tsc --noEmit` and `npm run build`.
- **Demo sign-in for API checks:** read `DEMO_PASSWORD` from `scripts/seed_demo.py` in code; never print or write it. Accounts: `faculty@demo-coaching.example` (teacher of DEMO-COA-PHY), `aspirant1..5@demo-coaching.example` (students), `professor@`, `registrar@`, `undergrad1..5@demo-college.example`, `teacher@`, `principal@`, `student1..5@demo-school.example`.
- **Route walker:** FastAPI here wraps included routers in `_IncludedRouter`; recurse through `route.original_router.routes` to list every `APIRoute` (194 routes).
- **Simulating an AI outage:** start the throwaway backend with `GROQ_API_KEY= GEMINI_API_KEY=` (empty) in front of the command; every AI call then raises `ProvidersUnavailable`.
- **Live checks that would create data** (lectures, plans, materials) go to a throwaway database: create one with a separate name via SQLAlchemy on the `postgres` maintenance DB, run `alembic upgrade head` and `scripts/seed_demo.py` with `DATABASE_URL` overridden, and drop it afterwards. Never reset, truncate or reseed the real database. For browser checks run a second backend (`--port 8001`, same override) and a second frontend (`VITE_API_URL=http://127.0.0.1:8001 npx react-router dev --port 5174`). Use `uv run --no-sync` if `uv` tries to re-download packages.
- **AI cost of testing:** every realignment spends Groq's daily token budget (a 4-lecture realign is a large share of it). Don't realign repeatedly just to re-check.
- **Browser sign-in without typing passwords:** sign accounts in from Python (`scratchpad/api.py`), save each token to `tok_<name>.txt`, serve them with `tokserve.py` (port 8002, CORS for 5173/5174), and set `localStorage.auth_token` from the page. For a password-change test, generate test passwords in Python, serve them the same way, fill the fields from the page script, then delete the files.
- **Layout checks:** an off-screen iframe of a set width inside the page reports `scrollWidth` and elements past the edge per route; more reliable than screenshots while the viewport is emulated.
- **Commit style:** `fix:`, `feat:`, `ui:`, `test:`, `docs:` prefixes; end messages with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Run a secret scan before committing.
