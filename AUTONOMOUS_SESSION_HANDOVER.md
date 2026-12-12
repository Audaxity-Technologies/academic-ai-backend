# Autonomous session handover

Read this first, then `AUTONOMOUS_PRODUCT_IMPROVEMENT_LOG.md` (same folder) for the audit, backlog and cycle history. Do not redo the audit.

## Where things stand
- **Branch:** `improve/autonomous-pass` in both repos, pushed to `origin`. Local `main` also holds the checkpoint commits but `origin/main` does not: pushing to `main` was refused by the session's permission guard. Merge the branch into `main` once reviewed.
- **Backend head:** see `git log -1` on the branch (last cycle commit `84cca43`, then a docs commit for these files).
- **Frontend head:** `52c414e`.
- **Current mission:** the user's frontend ownership brief (every page, every role, verified in the browser, one issue per commit). Cycles 15–40 in the log are that pass so far; its "Found, not fixed yet" list is the queue.
- **AI providers (2026-12-06):** unavailable by the end of the day (a probe raised `ProvidersUnavailable`); Gemini over quota, Groq at its daily token limit (rolling 24 h, recovers gradually), Ollama not running. Syllabus extraction and every AI job fail until one recovers. Confirming a syllabus needs only the local embedding model.
- **Uncommitted by design:** `academic-ai-backend/AUDAXITY_LECTURE_AUDIO_TEST.md` (never commit it).
- **Decided:** the accidental draft lecture "dup test" (`73942353-…`, DEMO-COA-PHY) stays; do not delete it.
- **Push to `main`** is refused by the permission guard even when the user asks; it needs a permission rule in the user's Claude Code settings.

## Exact next action
Continue the frontend pass from the log's "Found, not fixed yet" list. Cycles 38–40 closed the plan-notes contradiction, Student view drafts and session revocation. Still open there: the demo plan's 32 teaching sessions for 45 sessions' worth of syllabus hours (a teacher decision, now stated on the page), Student view stopping at the course page, and comparing demo classes 2–5 with the plan (needs a plan from the current syllabus or a realignment). Recording or uploading a lecture and a companion answer were not re-checked because AI providers were down. Backlog 3 (background lecture processing, `class_material_service.py` pattern) is still the largest reliability item.

**Auth note:** tokens now carry a password fingerprint (`password_stamp`, claim `pwd`); changing a password ends other sessions. Anything that mints tokens must pass the user's `password_hash` to `create_access_token`.

## How to work here
- **Start the stack:** PostgreSQL in Docker (`docker-compose.dev.yml`, port 5433). Backend: `uv run uvicorn app.main:app --host 127.0.0.1 --port 8000` from `academic-ai-backend` (no `--reload`: **restart it after every backend change before a live check**, a lesson from cycle 3). Frontend: `npm run dev` in `academic-ai-frontend` (port 5173).
- **Tests:** backend `uv run --with pytest python -m pytest -q` (expect 1 known failure, `test_lecture_voice`, missing `soundfile`). Frontend: `npx vitest run` (24 tests), `npx tsc --noEmit` and `npm run build`.
- **Demo sign-in for API checks:** read `DEMO_PASSWORD` from `scripts/seed_demo.py` in code; never print or write it. Accounts: `faculty@demo-coaching.example` (teacher of DEMO-COA-PHY), `aspirant1..5@demo-coaching.example` (students), `professor@`, `registrar@`, `undergrad1..5@demo-college.example`, `teacher@`, `principal@`, `student1..5@demo-school.example`.
- **Route walker:** FastAPI here wraps included routers in `_IncludedRouter`; recurse through `route.original_router.routes` to list every `APIRoute` (194 routes).
- **Simulating an AI outage:** start the throwaway backend with `GROQ_API_KEY= GEMINI_API_KEY=` (empty) in front of the command; every AI call then raises `ProvidersUnavailable`.
- **Live checks that would create data** (lectures, plans, materials) go to a throwaway database: create one with a separate name via SQLAlchemy on the `postgres` maintenance DB, run `alembic upgrade head` and `scripts/seed_demo.py` with `DATABASE_URL` overridden, and drop it afterwards. Never reset, truncate or reseed the real database. For browser checks run a second backend (`--port 8001`, same override) and a second frontend (`VITE_API_URL=http://127.0.0.1:8001 npx react-router dev --port 5174`). Use `uv run --no-sync` if `uv` tries to re-download packages.
- **Testing the teaching plan without AI:** `scratchpad/copy_syllabus.py <throwaway course id>` (run from `academic-ai-backend`) reads the demo course's confirmed syllabus from the real database read-only, uploads a placeholder document into the throwaway course, sets the same hierarchy and report, and confirms it (local embeddings only). Plans can then be generated, approved and edited without any AI provider. The script lives in the session scratchpad, not the repo; recreate it from this description if it is gone.
- **AI cost of testing:** every realignment spends Groq's daily token budget (a 4-lecture realign is a large share of it). Don't realign repeatedly just to re-check.
- **Browser sign-in without typing passwords:** sign accounts in from Python (`scratchpad/api.py`), save each token to `tok_<name>.txt`, serve them with `tokserve.py` (port 8002, CORS for 5173/5174), and set `localStorage.auth_token` from the page. For a password-change test, generate test passwords in Python, serve them the same way, fill the fields from the page script, then delete the files.
- **Dark theme:** `app/dark.css` is generated — change the source stylesheet and run `node scripts/build-dark-theme.mjs`; never hand-write `html.dark` rules in a source sheet (the generator remaps them a second time). Hand-tuned exceptions go in `app/dark-overrides.css`.
- **Accessibility sweep:** the off-screen iframe technique below also checks unnamed buttons/links, unlabelled fields, images without alt, duplicate ids and skipped heading levels per page in a few seconds.
- **Layout checks:** an off-screen iframe of a set width inside the page reports `scrollWidth` and elements past the edge per route; more reliable than screenshots while the viewport is emulated.
- **Commit style:** `fix:`, `feat:`, `ui:`, `test:`, `docs:` prefixes; end messages with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Run a secret scan before committing.

## Update 2026-12-11
Cycles 41–43 are on `main`: background lecture processing, recording from inside each subject (course banner, dashboard card button, class-list "Record" row) and an in-app leave guard while recording. Still to do: a real-microphone recording with real transcription, Student view past the course page, the demo plan/syllabus mismatch, and a retry button for failed lectures.

## Update 2026-12-11 (later)
Cycles 45–50 are on `main`: retry for failed lectures (`POST /lectures/{id}/retry`), a guided first-course setup, Student view carried into courses, a draft notice on unapproved notes, and the sign-up role chosen first. Still open: real-microphone recording with real transcription, a real syllabus through real AI extraction, the demo plan/syllabus mismatch, and Student view's server-built screens (revision sheet) counting the teacher's drafts.

## Update 2026-12-12 — production-readiness pass (cycles 51–58)
- **Mission:** the user's "final production readiness" brief: discover and fix what stops real customers, one verified commit per issue, pushed to the branch and `main` (`git push origin improve/autonomous-pass:main` works).
- **Done:** start-up refuses a placeholder secret or wildcard CORS; sign-in attempt limit; token renewal (`POST /auth/refresh`, website renews while open); production Dockerfile/compose/Caddy and `DEPLOYMENT.md`; AI teaching plans fitted to the printed hours; teaching PDF code indentation and glyphs; slide overflow and diagram word breaks. Details and verification in the log, cycles 51–58.
- **Waiting on the user:** how forgotten passwords are recovered (email reset needs an email provider; admin-issued reset links need none). Nothing exists today.
- **Config note:** `CORS_ORIGINS` no longer contains `*`. A throwaway frontend on another port needs `CORS_ORIGINS=http://localhost:5174` on its backend (the scratch API on 8001 is started that way).
- **Throwaway test setup in use:** database `academic_seedtest` (scratchpad `scratchdb.py`), API on 8001, website on 5174, `e2e_*.py` scripts and `e2e_state.json` in the scratchpad. Drop the database and stop both servers when finished; delete the test lecture's `debug_outputs/<id>_20261212_*` and `outputs/` files after checking them.
- **Next:** finish the real recording → notes → student question check; then the medium backlog in the log (enrolment privacy, Student view revision sheet, account deletion/retention, error tracking).

## Update 2026-12-12 (end of day) — cycles 59–64
- **Done since the last update:** real recording → notes → student tutor verified with real AI; per-person AI allowance; Student view Revise/Catch-up; React Router 8.5.4 and `npm audit` 0; request ids and error references; tests no longer write into `outputs/`. Throwaway setup removed; demo API (8000) and website (5173) running the final code.
- **Heads:** backend `f8a2400` plus the docs commit for these files; frontend `3f28954`. Both pushed to the branch and `main`.
- **Waiting on the user:** password recovery approach; whether to run `pip-audit` (blocked by the permission guard).
- **Next recommended action:** implement password recovery once decided; then enrolment privacy (invite-and-accept) and account deletion, both of which need a product decision first; then build and run the API image on a machine with disk space.

## Update 2026-12-12 — cycle 65, password recovery
- **Done:** emailed reset links and administrator-issued links (`app/services/password_reset.py`, `email_sender.py`, `/forgot-password`, `/reset-password`, panel on Teaching delivery). See the log, cycle 65. Heads: backend `3cf25d0` plus docs, frontend `0fdd6f7`.
- **Testing email locally:** start a local SMTP sink (`scratchpad/mailsink.py`, port 2525) and run the API with `SMTP_HOST=127.0.0.1 SMTP_PORT=2525 SMTP_SECURITY=none SMTP_FROM=...`. The API's email check refuses reserved domains such as `.test`: use example.com for throwaway accounts. Do not reset demo accounts' passwords; use the throwaway database.
- **Waiting on the user:** whether to run `pip-audit`; an SMTP provider for production.
- **Next recommended action:** enrolment privacy (invite-and-accept) and account deletion/retention, which need product decisions; then build the API image on a machine with disk space.
