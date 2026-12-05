# Autonomous product improvement log

Started 2026-12-06. Both repositories work on branch **`improve/autonomous-pass`** (pushed to `origin`). Pushing straight to `main` was refused by this session's permission guard, so every verified commit goes to that branch; merge it into `main` when you are happy (or allow pushes to `main`).

## Checkpoint before the first cycle

The AI tutor, voice chat, dark mode, notes redesign and demo-lecture seed from the previous session were uncommitted. Backend tests (527 passed, 1 known failure), `tsc` and the production build passed, and a secret scan found nothing, so they were committed as four logical commits:

| Repo | Commit | What |
|---|---|---|
| backend | `091bb90` | feat(tutor): lecture-aware AI tutor with voice chat |
| backend | `e549301` | feat(seed): recreate demo lectures 2-5 without AI calls |
| frontend | `7fb348b` | feat(student): AI tutor side panel, voice chat and redesigned notes |
| frontend | `d46a1ba` | feat(ui): dark mode across the app |

`AUDAXITY_LECTURE_AUDIO_TEST.md` stays uncommitted on purpose (instruction from an earlier session).

## Audit findings

### Verified sound (tested, no change needed)
- **Authentication coverage.** All 194 API routes enumerated; only `/health`, `/auth/login`, `/auth/register` and `/` are public. Registration accepts only `student` or `teacher`.
- **Tenant isolation.** Every GET route with a course, lecture, note, plan, class, material, conversation, syllabus, unit, topic or institution id was called with the coaching institution's ids as a college student, a college professor and the college registrar: all 401/403/404. A control run as an enrolled coaching student returned data, and teacher-only routes returned 403, so the probe is meaningful.
- **Conversation privacy.** A classmate gets 404 on another student's tutor and companion conversations.
- **Draft notes.** Students get 404 for any note that is not approved (`app/services/material_access.py`).
- **Session expiry (frontend).** A 401 clears the token and returns the user to sign-in with `?next=` set.
- **AI failure handling.** Notes generation, syllabus alignment and flashcards raise on model failure rather than returning invented content; failed alignment is shown as failed with a retry.
- **Slide pacing** (the old handover's top bug) is fixed: `deck_planner.normalise_minutes`.

### Backlog (highest priority first)
1. ~~`/health` always green~~ — fixed in cycle 2.
2. ~~No server-side duplicate-lecture guard~~ — fixed in cycle 3.
2a. ~~Write-endpoint authorization~~ — reviewed in cycle 4; one gap fixed.
2b. **Independent courses still enrol any student by email** and the response shows the student's full name, so a self-registered teacher can confirm whether an email has an account. Needs an invite-and-accept flow (product change). *(privacy)*
3. **Lecture processing is synchronous** — the request stays open ~100 s while notes are generated; a proxy with a 60 s limit would cut it. Needs a background job with status polling. *(reliability, larger)*
4. **Teacher journey not yet re-walked this session** in the browser: syllabus upload → plan → class materials (PDF/PPT opened) → recording. *(verification)*
5. **Institution journey** (dashboards, concerns) not yet walked this session. *(verification)*
6. **Frontend has no automated tests.** *(maintainability)*
7. **Tutor latency** — warm answers ~8 s, first answers after new lectures up to 57 s. *(performance)*
8. **Node 20 vs React Router's > 22.22 requirement** warns on every build. *(tooling)*

## Completed cycles

### Cycle 1 — pasted-transcript lectures timed out and could duplicate
- **Issue.** `academicAPI.processTranscript` used the default 30 s timeout; the server needs ~100 s (measured 102–118 s). The teacher saw "taking too long, try again" while the server went on to create the lecture, so trying again produced a duplicate.
- **Reproduced** in the browser with the app's own API module against a stub server that answers after 40 s: rejected at 30 s with "Try again in a moment".
- **Fix** (`app/lib/api/academic.ts`, `app/lib/api/client.ts`): 5-minute budget for transcript processing (same as audio upload); a timed-out *write* request now says to check whether it finished instead of inviting a retry; the caller's abort signal is honoured (it was silently replaced).
- **Verified.** Same stub: resolves at 40 s. A 2 s-timeout POST shows the new message; a caller abort cancels in ~0.5 s. `tsc` clean, production build passes.
- **Commit** frontend `2c5b3ca`, pushed to `origin/improve/autonomous-pass`.

### Cycle 2 — `/health` reported healthy during a database outage
- **Issue.** `/health` returned "healthy" without touching the database; the engine had no connect timeout, so an unreachable server hung requests on TCP.
- **Fix.** `app/api/v1/health/router.py` runs `SELECT 1` and answers 503 `unhealthy` when it fails; `app/database/database.py` sets `connect_timeout=5` for PostgreSQL.
- **Verified live.** Real backend: 200 in 7 ms. A second instance pointed at a closed port: 503 after 5 s. New `tests/test_health.py` (2 tests).
- **Commit** backend `2fa7f6e`, pushed.

### Cycle 3 — duplicate lecture submissions created duplicate lectures
- **Issue.** Nothing on the server stopped a second identical submission (double click, retry after a client timeout) from generating notes again and saving a duplicate lecture.
- **Fix.** New `app/services/lecture_submissions.py`: the same transcript/recording for the same course is processed once at a time (409 "already being processed"); a transcript already saved in the course gets 409 naming that lecture, before any AI call. A refused upload no longer leaves its audio file on disk. Wired into `app/api/v1/lectures/router.py`.
- **Verified live.** Resubmitting Lecture 5's transcript as the coaching faculty: 409 in 0.02 s, lecture count unchanged. 3 new tests (saved duplicate, concurrent duplicate, refused-upload cleanup).
- **Side effect to resolve (needs your decision).** My first live check ran against a backend that had not been restarted with the new code, so it went through and created a draft lecture **"dup test"** (`73942353-4302-4e27-8a16-7098408d17df`) in DEMO-COA-PHY. Its notes are draft (students cannot see it), alignment failed and it has no coverage rows, so it does not change any figure. The coaching teacher sees it in the lecture switcher as a draft. Not deleted, because deletion needs your approval.
- **Commit** backend `434507f`, pushed.

### Cycle 4 — write-endpoint authorization review; cross-institution enrolment
- **Review.** All 95 POST/PUT/PATCH/DELETE routes listed; each traced to its check (`get_course` teacher-owner, `owned_course`/`owned_class`, `get_document(write=True)`, `readable_note`, `resolve_target`, or a `user_id == current user` filter in the service). Courses, syllabus topics, teaching plans and classes, syllabus documents, flashcards, study goals, bookmarks, notifications, practice exams, question papers, lecture scripts, conversations and tutor are all scoped correctly.
- **Gap found.** `CourseService.enroll_student` let any teacher enrol any student account by email, including into an institution's course from another institution, and the response revealed the account's full name.
- **Reproduced** with a failing unit test (an institution course enrolled an outside student).
- **Fix.** A course with an `institution_id` now accepts only active members of that institution; others get the same 404 "Student not found" as an unknown email. Independent courses are unchanged (backlog 2b).
- **Verified live** (backend restarted first): college professor enrolling `aspirant1@demo-coaching.example` into DEMO-COL-DBMS → 404; unknown email → 404; the college's own student → 200; enrolment count 5 → 5.
- **Commit** backend `264b835`, pushed.

## Tests run (latest results)
- Backend: `uv run --with pytest python -m pytest -q` → 534 passed, 9 skipped, 1 failed (`tests/test_lecture_voice.py::test_a_language_the_model_cannot_speak_is_refused` — needs the `soundfile` package; failing before this work).
- Frontend: `npx tsc --noEmit` clean; `npm run build` passes. No automated frontend test suite exists.

## Known failures
- `test_lecture_voice` (missing `soundfile`), pre-existing.

## Current state
- Branch: `improve/autonomous-pass` in both repos.
- Last completed: cycle 4 (backend `264b835`, frontend `2c5b3ca`).
- Push to `main`: retried on 2026-12-06 at the user's request, refused again by the permission guard.
- Next task: walk the teacher journey (backlog 4) in the browser, on a throwaway database for anything that generates data.
