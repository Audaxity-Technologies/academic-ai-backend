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
4. ~~Teacher journey~~ — walked in cycles 5–8 (syllabus → plan → materials); recording a new lecture still to re-check once AI capacity is back.
4a. **AI capacity is the bottleneck.** Gemini is over its quota (billing) and Groq's free daily token budget (TPD) can be spent in an afternoon of realignments; Ollama is not running. Every AI feature then fails. Needs a paid tier, a second key, or a running local model. *(operations — your decision)*
4b. **Other one-attempt AI calls fail on a per-minute limit** (flashcards, practice exams, question papers, lecture scripts, tutor conversation: `max_retries=1`). They now *say* it is an AI outage (cycle 10); opting them into `rate_limit_waits` also needs longer frontend timeouts (30 s today). *(reliability)*
4c. ~~Concurrent realignments of the same lecture~~ — verified already safe: `align_saved_lecture` holds a `SELECT … FOR UPDATE` lock on the lecture until it commits, so a second run waits and then aligns against the current version.
4d. ~~"Could not be made last time"~~ — fixed in cycle 9.
4e. ~~Extraction failure says "Check the server log"~~ — fixed in cycle 9.
5. ~~Institution journey~~ — walked in cycles 12–13 (one leak fixed).
6. **Frontend tests: started** — Vitest 4 + 9 API-client tests (cycle 14). Next candidates: `lib/speech.ts`, syllabus/plan view helpers. *(maintainability)*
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

### Teacher journey walk (cycles 5–8), on a throwaway database
A second backend (port 8001) and frontend (port 5174) ran against a throwaway database (`academic_seedtest`, migrated and seeded with `seed_demo.py`), so nothing here touched the demo data. As the coaching teacher: uploaded `sample_syllabus.pdf` → extracted (8 units, 91 topics) → confirmed → realigned → set the timetable → generated and approved a plan (69 sessions; the term fits ~51 and the plan says so) → class 1 slides → opened existing generated decks and PDFs from the demo database (read-only).

### Cycle 5 — syllabus alignment failed whole lectures on a rate limit
- **Issue.** Realigning the course failed **4 of 4** lectures ("All providers failed"). Gemini answers 429 (quota) and Groq hit its tokens-per-minute limit part-way through a lecture's chunk-by-chunk verification; with one attempt per provider the whole lecture failed. Extraction run straight after a realignment failed the same way.
- **Fix** (`app/ai/llm/llm_client.py`): `generate_content(rate_limit_waits=N)` — when every provider failed and one said it frees up soon, wait the stated retry-after (5 s if none, capped 30 s) and try the chain again, at most N times. Opt-in; every other caller still fails fast. Alignment uses 3 (background job), extraction 2 (5-minute browser budget).
- **Verified live.** Realign went from 4/4 failed to 4/4 completed, waiting out 14 and then 18 rate limits with no failure. 6 new tests (`tests/test_llm_rate_limit_waits.py`).
- **Commit** backend `ba5627b`.

### Cycle 6 — syllabus confirm and realign showed no feedback; old lectures stayed at 0%
- **Issue.** The status line sat inside the upload panel, which closes once a syllabus is active, so "Realign all lectures" and the confirmation message showed nothing (the browser saw no change on click). Confirming a syllabus also left earlier lectures at 0% coverage until the teacher found the realign button.
- **Fix** (`app/components/workspace/syllabus.tsx`): the status renders under the coverage controls when the panel is closed; confirming queues realignment of existing lectures and says how many.
- **Verified live.** Realign shows "Alignment queued for 4 lectures…"; confirming version 2 shows "Matching the 4 lectures already recorded against it…" and coverage filled in. `tsc` clean, build passes.
- **Commit** frontend `cd06ea1`.

### Cycle 7 — daily limits were read as per-minute limits
- **Issue.** After three realignments Groq's **daily** token budget ran out. `classify_error` labelled "tokens per day (TPD)" as TPM and could not parse "try again in 5m24.192s", so a daily limit looked like a short one (pointless waits; with the per-provider backoff a correct reading would have meant a 60 s sleep before retrying an exhausted provider).
- **Fix.** TPD/RPD named; compound waits summed; waits only for per-minute limits or a stated wait within the cap; a provider at its daily limit is not retried — the client moves to the next provider.
- **Verified live.** Alignment with Groq over its daily limit failed on the first chunk with no waits; slides generation logged "groq hit its TPD limit, trying next provider". 2 more tests.
- **Commit** backend `7c4213f`.

### Cycle 8 — a failed teaching model read as the teacher's choice
- **Issue.** With "Use the teaching model" ticked and providers failing, the planner fell back to syllabus order (by design) but only said it was grouped "without a teaching model".
- **Fix** (`app/ai/planner/estimation.py`): the plan now also says the model could not be reached and that proposing again later lets it group the topics; a plan made without the model on purpose is unchanged.
- **Verified live** on the throwaway database. Test extended in `tests/test_teaching_planner.py`.
- **Commit** backend `cb1a07f`.

### Cycle 9 — failure messages a teacher can act on
- **Issue.** Extraction failures said "Check the server log and retry"; failed slides said only "Could not be made last time" (the stored reason said "Generating the ppt failed…").
- **Fix.** `LLMClient` raises `ProvidersUnavailable` (an `Exception` subclass, same message) when every provider fails. Extraction says the AI service is over its limit and the file is saved, or suggests a .docx/plain-text upload for other failures; materials use a shared outage message or "Making the slides failed part-way. Try again."; the classes panel shows the stored reason.
- **Verified live** (throwaway DB, Groq at its daily limit): the classes panel showed "The AI service is over its usage limit or not responding right now. Nothing was lost; try again in a few minutes."
- **Commits** backend `a7e8880`, frontend `8ccde23`.

### Cycle 10 — every AI feature names an outage as one
- **Issue.** Companion, tutor, flashcards ("Try a different source" — blaming the input), practice exams, past papers and lecture scripts answered a quota outage with their own "try again".
- **Fix.** `ai_failure_detail(exc, otherwise)` in `llm_client.py`, used at all seven 502 sites.
- **Verified live** with the AI keys blanked on the throwaway backend: a student's companion question returned the outage message. New test in `tests/test_conversation.py`.
- **Commit** backend `0502c39` (its `tutor_service.py` also carries cycle 11's refactor; take the two commits together).

### Cycle 11 — study companion could not see newly approved lectures
- **Issue.** Found while checking cycle 10: on the freshly seeded database the companion answered "I could not find relevant material in the available course content" about lectures the student could see. The course search index was rebuilt only by the tutor (when stale) or a teacher's button; the companion and past-paper explanations searched whatever index existed. Any course where nobody had opened the tutor since the last approval was affected; the seeded database had 0 indexed passages.
- **Fix.** The tutor's staleness check moved to `app/rag/indexer.py` (`ensure_course_index`); `answer_question` calls it before searching; the tutor delegates. Also removed `test_rag_pipeline.py`'s fake `llm_client` module, which shadowed the real one when that file ran first.
- **Verified live.** First companion question on the throwaway DB built the index (22 passages — the demo DB's count for the same lectures) and reached the model. 2 new tests.
- **Commit** backend `9aa683b`.

### Cycle 12 — students received every delivery concern in their institution *(security)*
- **Issue.** Walking the institution journey as the coaching director, then probing as a student: `GET /institutions/{id}/delivery` scoped its courses to the caller, but its `raised` history was queried for the whole institution. `aspirant1` saw 0 courses and 1 concern — the reason, finding, the director's message to the teacher and the director's name.
- **Fix** (`app/api/v1/institutions/delivery_router.py`): history limited to the caller's visible courses; skipped when there are none.
- **Verified live** (demo backend restarted): director 1 course / 1 concern; faculty and student 0 / 0. New test in `tests/test_delivery_health.py` (fails without the fix).
- **Commit** backend `3fb22a4`.

### Cycle 13 — `/institution` was a 404
- The only institution page is `/institution/delivery`; the bare address now redirects there. Frontend `071cefb`.

### Within-institution access sweep (no further change needed)
Every `GET /institutions/{id}/…` route called as a coaching student, teacher and owner: people and settings refuse students and teachers (403); groups, courses, campuses and overview return empty or scope-restricted data to them; the institution profile and academic years are shared, which is appropriate.

### Cycle 14 — first frontend unit tests
- **Issue.** No automated frontend tests, so fixes like cycle 1's could regress unnoticed.
- **Change.** Vitest 4 (newest line supporting Node 20 + Vite 8), `npm test`, separate `vitest.config.ts`; `app/lib/api/client.test.ts` (9 tests: timeout wording for GET vs POST, caller abort, server message passthrough, validation errors, non-JSON fallback, 204).
- **Verified.** 9 pass; breaking the POST wording or caller-abort handling fails 2. `tsc` clean, build passes.
- **Commit** frontend `2d8a77f`.

### Checked and sound in this walk
- Syllabus upload, extraction (with honest review warnings), confirmation and versioning; timetable form; capacity warning when the syllabus needs more sessions than the term holds; plan approval; background slide generation with progress and a retry button.
- Generated class 6 deck (demo database): 16 slides, nothing off-slide, speaker notes on every slide. Class 1 teaching PDF: 5 pages, clean layout.

## Frontend ownership pass (2026-12-06, cycles 15–30)

The user added a frontend mission: inspect every page for every role in the browser, fix what is broken or inconsistent, verify, commit and push one issue at a time. Walked the student (aspirant1), teacher (faculty), and institution owner (director) journeys on the demo stack, plus a phone (375 px), tablet (768 px) and desktop sweep. Each fix was checked in the browser after the change.

### Cycle 15 — students were told about lectures they could not open *(backend)*
- **Issue.** The student notification list showed "New lecture: dup test", the teacher's draft, linking to a course page that did not list it (students only see lectures with approved notes).
- **Fix.** New-lecture notices cover only lectures with approved notes, link to those notes, and skip lectures whose notes were announced in the same pass (`student_notification_service.collect`).
- **Verified.** Postgres test extended (passes with the fix, fails without), on a throwaway database. Already-delivered rows are untouched.
- **Commit** backend `5c9bfcd`.

### Cycle 16 — percentages printed with two decimals
- "26.14%" on teacher cards, syllabus panels and student progress. New `app/lib/format.ts` `shownPercent()` (whole numbers; never "0%" for a little progress or "100%" for nearly done; dash when missing), used at 16 sites, with unit tests. Frontend `147edd9`.

### Cycle 17 — teachers dropped into student navigation
- `/workspace/courses` listed a teacher's courses under student navigation as "Everything you are enrolled in"; it now redirects teachers to `/teach/courses`. The overview's "Elsewhere" panel said notes and enrolment "stay where they were"; it now names the Notes and students page and links to it. "Student view" no longer claims to show exactly what a student sees (the teacher also sees drafts). Frontend `531bf09`.

### Cycle 18 — panel titles as loud as the page title
- Panel `h2`s (syllabus, practice, flashcards, planner, teacher tools) came from the base sheet at 29 px against a 33 px page title. Inside the app they now use the section heading scale. Frontend `66a3c39`.

### Cycle 19 — "Withdraw approval" was the primary button
- On an approved note it was the filled primary action; now outlined. "Approve for students" stays primary on drafts. Frontend `3986ca9`.

### Cycle 20 — tab titles and three mis-styled headings
- The shells set the browser tab title from the page heading ("Demo Physics", "Class 6: …" instead of "Course", "Class workspace"); home pages use "Home" and "Teaching" rather than the greeting. The note page showed its title twice (a hiding rule stopped matching after a markup change). The teaching plan heading and "Raised about your courses" rendered as body text. Frontend `797f65b`, `cbe7ad5`.

### Cycle 21 — delivery dashboard said a 6-day-old course was 93% through its term *(backend)*
- **Issue.** Director's dashboard: "26% covered, 93% of term gone … 67% behind", a "needs attention" flag, while the course's own plan reported nothing behind. The course has its own dates (30 Nov – 22 Mar), but the window came only from its academic group, which had just a calendar year.
- **Fix.** `delivery_repository._terms`: a course's own start and end dates come first; group term, then group year, remain the fallback.
- **Verified live.** The same course now reads 5% of term elapsed and is no longer flagged. New test fails without the fix.
- **Commit** backend `ad84e5d`.

### Cycle 22 — the student home page scrolled sideways on phones
- A later rule in `student-refresh.css` gave course cards a 380 px minimum column (398 px of content on a 375 px screen), outranking the phone override. Capped at the available width; shortcuts go two by two under 420 px. Frontend `bc215af`.

### Cycle 23 — "of 1 courses"
- The delivery headline counts now agree with their numbers (shared `plural()` helper). Frontend `03444a3`.

### Cycle 24 — no way to change your name or password *(backend + frontend)*
- **Issue.** Profile showed name and email read-only; no password change existed anywhere. The API accepted a one-letter password at registration (only the form asked for 8).
- **Fix.** `PATCH /api/v1/users/me` (name), `POST /api/v1/users/me/password` (needs the current password; a wrong one is 400, not 401, so the interface does not sign the person out); passwords are 8–128 characters wherever set. Profile's "You" section opens a name form and a password form.
- **Verified** on a throwaway database through the real frontend: name saved, tidied and shown in the top bar at once; confirmation mismatch caught; wrong current password shown and still signed in; after a real change only the new password signs in; a 3-character registration is refused (422). Generated test passwords only, never shown.
- **Commits** backend `4ab2bd1`, frontend `eb2a741`.

### Cycle 25 — lecture numbers differed by role *(backend + frontend)*
- **Issue.** The teacher's lecture list counted drafts, so the student's "Lecture 5" was the teacher's "Lecture 6". The study companion used a third order (by recording time only), so "explain lecture 3" could mean a different lecture from the one the notes page called Lecture 3.
- **Fix.** One rule everywhere: teaching order is the planned class date when the lecture is linked to a class, else when it was recorded; ties go to class sequence, then note creation. Only approved notes get a number. Drafts keep their place in the teacher's list, unnumbered, labelled "Draft" / "Not shared"; the heading counts what students can see. The companion uses the same rule (`tutor_service.teaching_order`).
- **Verified.** Teacher and student pages show the same numbers on the demo course; unit tests on both sides (frontend `lecture-library.test.ts`, backend `test_lectures_are_numbered_by_the_notes_page_rule`) fail without the change.
- **Commits** backend `c26c140`, frontend `389f6a7`.

### Cycle 26 — the Notes and students page had no students
- The teacher's course page linked from "Notes and students" opened on notes, with a "Track" group (the student's practice and progress tools) where enrolment should be. Teachers now get a "Students" group: Enrolment and Class understanding. Enrolling an address already on the list is answered on the spot ("X is already enrolled."), success names the student, and the empty state says what to do. Frontend `b57d2cc`.

### Cycle 27 — "Student not found" when enrolling *(backend)*
- An unknown address returned a bare "Student not found". It now says no student who can join the course uses that address, and to check it or ask the student to sign up with it first. Backend `346584e` (restart the API to see it).

### Cycle 28 — approval messages described a step that no longer exists
- Approving, withdrawing and editing notes still told teachers to "prepare course search" — the companion rebuilds its index by itself since cycle 11. Messages now say what happens (students see the note; the companion uses it from the next question), the button reads "Update the AI tutor now", and the landing FAQ no longer mentions the old step. Frontend `3e6aed5`.

### Cycle 29 — the teaching plan page built 10,736 menu options
- Each topic row carried a full "move to class" list (36 classes × 298 topics). The list now fills when it is opened or focused, so the page renders without the wait. Adding a class explains that it has no date yet and how to fit it into the timetable. Frontend `d19b3aa`.

### Cycle 30 — disabled buttons showed a "busy" cursor
- `button:disabled` used `cursor: wait`, so every unavailable action looked like it was loading. Now `not-allowed` with reduced opacity. Frontend `d19b3aa`.

### Teacher write workflows checked on a throwaway database
Throwaway database `academic_seedtest` (seeded, then dropped), its own API on 8001 and frontend on 5174, generated test accounts only:
- Account: name change and password change (cycle 24).
- Enrolment: unknown address, duplicate, remove with confirmation, re-enrol.
- Notes: edit an approved note (goes back to draft, students lose it), approve again.
- Delivery settings: an end date before the start is refused; minimum sessions per week is 1.
- Teaching plan without AI: the demo course's confirmed syllabus was copied read-only into the throwaway course (`scratchpad/copy_syllabus.py`, then `confirm()` with the local embedding model), a plan was generated, approved, a class added, the remaining classes re-dated, a topic moved.
- Class page: marked held, then not held.
- Not checked: recording or uploading a lecture and a successful companion answer — AI providers were unavailable all day (`ProvidersUnavailable`).

### Checked in this pass, no change needed
- No horizontal overflow at 375 px on any teacher, institution, student or public page after cycle 22. No console errors on fresh loads (the errors seen were dev-server reload artefacts).
- The landing header wrap seen once at ~800 px did not reproduce at 768 or 800 px (a hidden-pane rendering artefact).

### Found, not fixed yet (backlog)
- **Plan rationale contradicts the plan.** "How this plan was made" on the demo plan says 45 lecture sessions plus revision and assessment (50 in all); the approved plan has 36. AI correctness: the notes should be regenerated or checked against the saved plan.
- **Password change does not end other sessions** (stateless JWTs, no revocation). Fine for now; worth a token version column later.
- ~~Classes 4 and 5 marked held with future dates~~ — checked: only the teacher (or the seed) marks a class held, and holding a class before its planned date is legitimate (it was taught early). No change.
- **Delivery settings form** keeps showing an earlier error message when the browser's own validation blocks the next submit.
- **"No plan yet" logs 404/409 in the console** on courses without a plan; expected API answers, but noisy.
- **Teacher "Student view"** is the student pages under the teacher's own permissions, so drafts appear; a true preview needs backend support.

## Tests run (latest results)
- Backend: `uv run --no-sync --with pytest python -m pytest -q` → 556 passed, 9 skipped, 1 failed (`tests/test_lecture_voice.py::test_a_language_the_model_cannot_speak_is_refused` — needs the `soundfile` package; failing before this work). The opt-in Postgres test (`AUDAXITY_DATABASE_INTEGRATION=1`, throwaway database) passes.
- Frontend: `npx vitest run` → 16 passed; `npx tsc --noEmit` clean; `npm run build` passes.

## Known failures
- `test_lecture_voice` (missing `soundfile`), pre-existing.

## Current state
- Branch: `improve/autonomous-pass` in both repos.
- Last completed: cycle 30 (backend `346584e`, frontend `d19b3aa`).
- Push to `main`: retried on 2026-12-06 at the user's request, refused again by the permission guard.
- AI providers on 2026-12-06: unavailable (`ProvidersUnavailable` on a probe); large AI jobs and syllabus extraction fail until they recover.
- Next task: continue the frontend pass — the delivery settings form's stale error, the quiet "no plan yet" handling, then the remaining backlog. Backlog 3 (background lecture processing) remains the largest reliability item; re-check recording and a successful companion answer once AI capacity returns.
