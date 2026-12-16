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

## Frontend ownership pass (2026-12-06, cycles 15–40)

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

### Cycle 31 — course forms kept a stale message
- After a refused save (end date before start) the error stayed while the teacher corrected the form, and again when the browser's own checks blocked the next submit. The delivery settings and new-course forms clear the error (and "saved") on the next edit. Verified with every write request blocked in the page. Frontend `3604b30`.

### Cycle 32 — the plan's topic editor offered another syllabus version *(backend + frontend)*
- **Issue.** On the demo course the approved plan was built from syllabus version `a74d…`, but a newer version `2bc1…` had been confirmed since. The editor listed the newer version's topics: every class showed no topics ticked (0 of 171 allocated topics matched), and any addition was refused with a list of raw ids, because `set_class_topics` only accepts the plan's version.
- **Fix.** `plannable-topics` answers with the current plan's version (the confirmed one when there is no plan) and adds `active_syllabus_document_id`. The plan page says when the plan follows an earlier syllabus and how to plan from the current one. Plannable topics are fetched only once a plan exists, which also removes the 409 logged on courses without a confirmed syllabus. The SQLite test schema now mirrors the partial one-active-version index (`sqlite_where`), so tests can hold two versions.
- **Verified.** Class 1's three topics show ticked (93 topics from the plan's version); notice shown on the demo plan. Two new tests fail without the fix.
- **Commits** backend `4d0df45`, frontend `a015db2`.

### Cycle 33 — class pages called taught topics "missed" *(backend + frontend)*
- **Issue.** Class delivery joined a lecture's syllabus mappings across every version. Demo lectures 2–5 were aligned only to the newer version, so class 2 reported "Schema Evolution" missed while listing "Schema Evolution" as taught beyond the plan (same topic, other version).
- **Fix.** Only evidence against the plan's own version is compared. When the linked lectures were aligned only to another version, the report says so (`comparable: false`), lists nothing as missed or extra, and says whether to re-plan from the current syllabus or retry the lecture's alignment. The class page shows that explanation instead of "0/3 evidenced".
- **Verified.** Demo class 1 is compared within its version (no duplicate extras); classes 2–5 explain the mismatch. Two new tests fail without the fix.
- **Commits** backend `2d6dbbd`, frontend `0f64f2d`.
- **Left for the teacher:** on the demo course, classes 2–5 can be compared again only after a plan from the current syllabus is approved (or the lectures are realigned to the plan's version, which needs AI).

### Cycle 34 — all-number dates
- Ten places printed "12/6/2026, 12:45:52 AM" (one forced en-IN, "6/12/2026"): day and month swap between readers. Shared `shownDate()` / `shownDateTime()` spell out the month, drop seconds and keep calendar dates on their own day in every time zone. Unit tests. Frontend `93c095e`.

### Cycle 35 — a missing course offered tabs, or a retry that cannot work
- The teacher's course page drew its tabs and "Notes and students" under a raw "Course not found"; the student course page offered "Try again" for a 404. Both say the course is not available and lead back to My courses. The class page no longer repeats the API's "Planned class not found." above its own explanation. Frontend `371f802`.

### Cycle 36 — validator wording reached the sign-in form
- "someone@gmail" (the browser accepts it) showed "email: value is not a valid email address: The part after the @-sign is not valid…". The shared API error formatter now writes the common cases as instructions ("Enter a valid email address, such as name@example.com.", "Password needs at least 8 characters.", "Name is required.") and keeps other messages under a readable field name. Unit tests. Frontend `1eb46b9`.

### Cycle 37 — class lists skipped heading levels
- Plan and Classes tab rows were h4 under an h2, and the class quick panel's labels h5. Now h3 and h4, styled by class so the generic `.student-section h3` rule does not change them. `dark.css` regenerated from its sources (it was missing the phone shortcut grid's dark border; the hand-written copy, which the generator remapped twice, is removed). Frontend `3e92a8b`.

### Cycle 38 — "How this plan was made" contradicted the plan *(backend + frontend)*
- **Issue.** The demo plan's notes said "45 lecture sessions plus 3 revision and 2 assessment sessions (total 50)"; the plan has 36 (32 teaching). That line is the teaching model's own note, stored word for word beside the planner's statements and never checked. The model also packed 45 sessions' worth of printed syllabus hours into 32, and nothing said so.
- **Fix.** The panel opens with the plan's make-up counted from its classes ("36 sessions: 32 teaching, 2 revision and 2 assessment"), warns when the syllabus hours need more teaching sessions than the plan has, and labels the stored list as notes from the proposal. New plans prefix the model's notes with "Teaching model's note:" (the fallback allocator's notes are the system's and stay unmarked).
- **Verified** on the demo plan; backend test fails without the change.
- **Commits** backend `a48d22c`, frontend `cbc34f7`.

### Cycle 39 — "Student view" showed drafts *(backend + frontend)*
- **Issue.** A teacher's Student view is the student pages under their own account. The student endpoints gave teachers drafts: the home page offered an unapproved note as the newest lecture, and the library counted 6 notes where students see 5.
- **Fix.** The student note routes (library, facets, home page, course lecture list) apply approval for every caller; drafts are reviewed on the teacher's course page, which is unchanged. Teachers on the student pages see a slim "Student view" banner with "Back to teaching"; an unapproved note opened directly says students cannot see it yet; the teaching home's description no longer says drafts are shown.
- **Verified.** Teacher's student home and library now match the student's (same newest lecture, 5 notes). Two unit tests fail without the change; the opt-in Postgres test, updated for the new rule, passes on a throwaway database.
- **Commits** backend `31bd741`, frontend `9f5ad06`.

### Cycle 40 — a password change did not end other sessions *(backend + frontend, security)*
- **Issue.** Stateless tokens: a session signed in before a password change (lost phone, shared computer) stayed valid until expiry.
- **Fix.** Each token carries a short HMAC fingerprint of the stored password hash (keyed with the signing secret, so the readable token reveals nothing). A token whose fingerprint no longer matches is refused with 401 "Your password was changed. Sign in again with the new one." No database change. `POST /users/me/password` now returns a fresh token (200, was 204) and the client stores it, so the device that made the change stays signed in. Tokens from before the change carry no fingerprint and are accepted until they expire (60 minutes), so deploying signs no one out.
- **Verified** live on a throwaway database: two sessions, a change from one; the other gets 401, the fresh token works, only the new password signs in. In the browser (throwaway frontend): token replaced, still signed in after navigating, the other session refused. Generated test passwords only, deleted afterwards.
- **Commits** backend `84cca43`, frontend `52c414e`.

Also: `HTTP_422_UNPROCESSABLE_ENTITY` (deprecated) replaced by the current name, same status code — backend `0e8336e`.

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
- Unknown address: a proper 404 page. Missing note and class: clear "not available" pages.
- Sign-in and sign-up: every field labelled with the right autocomplete; no overflow at 375 px; a wrong account gets "Invalid email or password" without signing anyone out.
- Accessibility sweep (16 pages, all three roles): no unnamed buttons or links, no unlabelled fields, no images without alt text, no duplicate ids, one h1 per page, no skipped heading levels after cycle 37.
- Muted text in dark mode is about 9:1 against its background and visibly dimmer than headings (backlog item closed).
- The notes reader's table of contents scrolls sideways on phones by design.
- The student's "New lecture: dup test" notification was delivered at 14:16 IST, before the cycle 15 fix (14:21); it is an old row, not a regression. Real data left as is.
- `/plan` still answers 404 for "no plan yet" (the API's documented answer, handled quietly by the page; the browser itself logs it).
- No horizontal overflow at 375 px on any teacher, institution, student or public page after cycle 22. No console errors on fresh loads (the errors seen were dev-server reload artefacts).
- The landing header wrap seen once at ~800 px did not reproduce at 768 or 800 px (a hidden-pane rendering artefact).

### Found, not fixed yet (backlog)
- **The demo plan teaches 45 sessions' worth of syllabus hours in 32 teaching sessions** (cycle 38 now says so). A teacher decision: add classes or accept fuller sessions.
- ~~Student view stops at the course page~~ — fixed in cycle 47.
- **Student view, Revise tab:** the revision sheet (and other server-built student screens) counts the teacher's draft lectures, because those endpoints include drafts for a teacher. Lecture notes themselves are filtered.
- ~~Classes 4 and 5 marked held with future dates~~ — checked: only the teacher (or the seed) marks a class held, and holding a class before its planned date is legitimate (it was taught early). No change.

## Tests run (latest results)
- Backend: `uv run --no-sync --with pytest python -m pytest -q` → 564 passed, 9 skipped, 1 failed (`tests/test_lecture_voice.py::test_a_language_the_model_cannot_speak_is_refused` — needs the `soundfile` package; failing before this work). The opt-in Postgres test (`AUDAXITY_DATABASE_INTEGRATION=1`, throwaway database) passes.
- Frontend: `npx vitest run` → 24 passed; `npx tsc --noEmit` clean; `npm run build` passes.

## Known failures
- `test_lecture_voice` (missing `soundfile`), pre-existing.

## Current state
- Branch: `improve/autonomous-pass` in both repos.
- Last completed: cycle 50 (frontend `d9c82c7`, backend `403a0ca`).
- Push to `main`: working; every cycle through 43 is on `main`.
- AI providers on 2026-12-06: unavailable (`ProvidersUnavailable` on a probe); large AI jobs and syllabus extraction fail until they recover.
- Next task: continue the frontend pass from the "Found, not fixed yet" list above. Backlog 3 (background lecture processing) remains the largest reliability item; re-check recording and a successful companion answer once AI capacity returns.

### Cycle 41 — lecture processing moved to the background *(backend + frontend; backlog 3)*
- Submitting a transcript or recording now answers 202 at once; notes are made in a background task (`app/services/lecture_processing.py`) and the page polls `GET /lectures/{id}`. Failures are stored in the new nullable `lectures.processing_error` column (migration `p2c3d4e5f6a7`, additive; tested down and up on a throwaway database), so an AI outage is named as one. A lecture left `processing` by a restart becomes a retryable failure. The duplicate guard is held until the background run ends.
- Verified on a throwaway database through the real UI with note generation stubbed (AI down): POST 202, four polls, notes shown. Backend 569 passed + known failure; frontend 24 passed, tsc clean.
- **Not finished:** the failure path in the browser was interrupted (session time limit); unit tests cover it. **Before restarting the demo API on this code, run `alembic upgrade head` on the demo database** (adds the column); the running demo API still has the previous code.

### Cycle 42 — recording a lecture lives inside each subject *(frontend `32e2385` → `76b9300`)*
- A first pass added a global "Record a lecture" action; replaced at the user's direction, because a teacher teaches several subjects. Recording now starts from inside a course: a "Record a lecture" banner on the course page and a "Record a lecture" button on each dashboard course card open `/teach/courses/:courseId/record`, with the course fixed by the URL and the class chosen from the teaching plan (the next planned class suggested). `/teach/record` only redirects.
- The dashboard lists the five newest lectures across courses with their status (Making notes / Notes ready / Failed).
- Leaving mid-recording, or with an un-uploaded recording, through an in-app link now asks first (`useBlocker`), so audio is no longer lost silently.
- Failure path from cycle 41 checked in the browser (stubbed processing on a throwaway database): failure shown and kept on the dashboard after leaving the page.

### Cycle 43 — Record from the class list *(frontend `bf6bfa5`)*
- Each opened class in the Classes tab has a "Lecture recording" row beside Slides and Teaching PDF: "Record" when none exist, "Record again" with the count otherwise; hidden for cancelled classes. It opens the course's record page with that class preselected (`?class=`).
- Verified on the demo: class 6 preselected; held class 5 shows "Record again". Nothing recorded into the demo database. tsc clean, 24 tests pass, build passes.
- Not checked: a real microphone and real transcription (the built-in browser blocks the mic; tested with a synthetic audio stream). Needs a test by the user.

### Cycle 44 — syllabus setup rebuilt as a guided flow *(frontend `93e9bb4`; backend wording)*
- **Issue (user):** the syllabus tab, the first thing a teacher uses on a new course, was a bare file input, a separate "Extract syllabus" button, nested Number/Title/Description/Pages forms and a long run of controls. Not production level.
- **Fix:** new `app/components/workspace/syllabus-setup.tsx`. Three visible steps (Upload → Extract topics → Review and confirm); drag-and-drop with file checks and upload progress; extraction starts by itself and shows live stages; failure names the cause with Try again / Upload a different file; review is an outline editor (unit cards, numbered topic rows, subtopics, details on demand) with extraction warnings first, inline validation that blocks Confirm, a sticky Save draft / Confirm bar and a leave-page guard. Unfinished drafts resume automatically. A confirmed syllabus is a one-line summary with "Upload a new version"; confirming offers "Build the teaching plan". Coverage regrouped (one header, headline figure with segmented bar, unit rows with bars). The backend's AI-outage message now says "choose Try again" to match the button.
- **Verified** on a throwaway database with only the AI structuring step stubbed: drop → upload → staged extraction → review → blank-title validation → save draft → reload resumes → confirm → plan link; new version → failure → cancel → resume → retry; desktop and 375 px (no sideways scroll; titles on their own line on phones), light and dark. Demo data untouched; test uploads and the throwaway database removed. tsc clean, 24 frontend tests, build, 77 backend syllabus tests pass.

### Cycle 45 — Try again for a failed lecture *(backend `403a0ca`, frontend `5fcc9ba`)*
- **Issue:** a lecture whose notes failed (AI outage, restart) could only be fixed by uploading the same recording or transcript again, creating a second lecture.
- **Fix:** `POST /lectures/{id}/retry` (owner only; 409 unless failed, or if the recording file is gone) puts the lecture back to processing from what was saved. The dashboard's recent lectures and the class page show the reason and a Try again button, and poll while notes are being made; the record page offers Try again after a failure instead of a second upload. Class workspace payload now carries `processing_error`.
- **Verified** on a throwaway database with note generation stubbed to fail, then succeed: record page failure → Try again → notes; dashboard row Failed → Try again → Making notes → Notes ready by itself. 3 new backend tests (31 in the file pass).

### Cycle 46 — a new teacher's first course *(frontend `a111352`)*
- Empty teaching home is a four-step "Set up your first course" guide; its button opens the course form directly (`/teach/courses?new=1`). The form is grouped (The course / Timetable), focuses the first field, has Cancel and a next-step line; the duplicate empty card under the open form is gone.
- Teaching plan tab names only what is missing (syllabus and/or timetable) with a link to it, and hides the disabled generate controls until a plan is possible. Recording banner copy no longer says "academic insights".
- Verified with a newly registered teacher on the throwaway database: home → form → course → syllabus tab; timetable-missing case → Set the timetable → plan generated and approved.

### Cycle 47 — Student view carries into the course *(frontend `d27e6cf`)*
- The student shell marks the browser tab's session as Student view for a teacher, the teacher shell clears it; `/workspace/courses/:id` then renders the student layout with approved notes only and an "Open this course as its teacher" link. Notes and students from the teaching side is unchanged. All 11 student tabs load without errors in this mode.

### Cycle 48 — drafts say they are hidden *(frontend `9cf5bd6`)*
- A draft's notes open with "Students cannot see these notes yet" and what to do; the Study hint no longer claims "as students see it"; the page's main button records a lecture instead of opening the older Prepare a lecture screen.

### Cycle 49 — sign-up role chosen first *(frontend `d9c82c7`)*
- The Teach / Learn choice was a dropdown under the password defaulting to student (a role cannot be changed later). Now two option cards at the top with no default; `?role=` still preselects. Verified a teacher sign-up lands on the new guide; light and dark.

### Cycle 50 — checks
- 375 px sweep of 12 student and 13 teacher routes: no sideways scroll, no unnamed controls or unlabelled fields (two hits were buttons inside a collapsed panel). Throwaway database dropped; test lecture files removed. Demo API restarted on the new code (no migration).

## Production-readiness pass (2026-12-12, cycles 51–)

Brief: take Audaxity to production readiness across every dimension (security, deployment, AI quality, all three roles), one verified commit per issue. AI providers were available today (Gemini intermittently 504, Groq GPT-OSS 120B up), so the core AI workflows were run for real on a throwaway database for the first time since 2026-12-06.

### Audit additions (this pass)
**Critical / high, found and fixed below:** placeholder signing secret accepted at start-up; wildcard CORS; no limit on password guessing; sign-in tokens expired after 60 minutes with no renewal (a long recording's upload got 401 and the recording was lost); no backend container, no production stack, no deployment guide; AI plans discarded or compressed to half the syllabus hours; code examples in teaching PDFs printed without indentation; black boxes for typographic characters in PDFs; slide points cut off; diagram labels broken mid-word.

**Open, needs a decision (asked):** no way to recover a forgotten password (no self-service reset, no admin reset). Options: (a) email reset links, which need an email provider (SMTP or SendGrid etc., an external prerequisite); (b) institution owners/administrators issue a one-time reset link to hand to a member, which needs no email but leaves independent teachers and students without recovery; (c) both.

**Open, medium:** enrolment by email in an independent course reveals whether an account exists and its name (needs invite-and-accept); no account deletion or data-retention policy; Student view's revision sheet counts teacher drafts; one-attempt AI calls fail on per-minute limits (backlog 4b); `debug_outputs/` has old sample-lecture transcripts tracked in git from before it was ignored (public course material, not user data); no error tracking service; single API process (in-process jobs and an in-memory sign-in limiter, documented in DEPLOYMENT.md).

**Open, low:** teaching PDF orphans the "Suggested teaching sequence" heading at a page end; plan dates in the PDF info table are all-number; deterministic fallback splits a 2-hour guest-lecture topic into 3 sessions (ceil of 2.4); "N sessions have no date" can be off by one against the undated count.

### Cycle 51 — transcription hinted with the class's planned topics *(backend `62bef93`)*
- Committed at the user's request: work found uncommitted from an earlier session. An audio lecture recorded in a planned class passes that class's topic titles to faster-whisper as `hotwords` (capped to Whisper's prompt budget); no hints outside a planned class; a failed lookup never blocks transcription. 43 tests in the two touched files pass.

### Cycle 52 — unsafe start-up refused *(backend `72db00f`, security)*
- `JWT_SECRET_KEY` fell back to the placeholder `change_me` when unset: a server deployed without it accepted forged tokens. Start-up now stops with a clear message if the secret is missing, a known placeholder or under 32 characters, or if `CORS_ORIGINS` contains `*`. `CORS_ORIGINS` defaults to the local site and reads a comma list or JSON. Verified: the server refuses to start with the placeholder; a foreign origin's preflight is refused, localhost:5173's allowed. 5 new tests.

### Cycle 53 — password guessing limited *(backend `99588e3`, security)*
- Five wrong passwords for one email in 15 minutes, or thirty from one address, answer 429 with `Retry-After` and "Too many sign-in attempts. Try again in N minutes."; success clears the email's count; unknown emails pay one hash check so timing does not reveal accounts. In-memory per process (documented). Verified with curl (5×401 then 429) and on the sign-in page. 6 new tests.

### Cycle 54 — deployment *(backend `4e3058c`, frontend `363e768`)*
- Backend `Dockerfile` (uv from the lock, non-root, health check, one worker with proxy headers), `.dockerignore`, `docker-compose.prod.yml` (pgvector DB not published, API, website, Caddy with automatic HTTPS, every secret required), `deploy/Caddyfile`, `.env.production.example`, and `DEPLOYMENT.md` (external prerequisites, first deployment, updates, backups and restore, monitoring, known limits, pre-launch checklist). Website image now requires `VITE_API_URL` at build time and runs as non-root; `.env` kept out of the build context.
- Verified: `docker build --check` on both, `docker compose config`, `caddy validate`; the website image was built and served `/login` (200) as user `node`. **Not verified:** building the API image (several GB of CUDA/Torch wheels; C: drive has 27 GB free) and a real HTTPS deployment (needs a server and DNS).

### Cycle 55 — sessions in use are renewed *(backend `8cd30c6`, frontend `97f34cc`)*
- Tokens lasted 60 minutes with no renewal: a teacher who signed in and recorded a long class got 401 on upload, was signed out and lost the recording. `POST /auth/refresh` exchanges a valid token (same password stamp; tokens carry `auth_time`; renewal stops after `SESSION_MAX_HOURS`, default 12). The website renews when under 20 minutes remain (every 4 minutes and on returning to the tab). Other tabs used to reload on any token change, which would have discarded a recording in progress; a renewal for the same account is now ignored there.
- Verified in the browser with an 8-minute token: renewed to 60 minutes on page load, one request, the other tab not reloaded. 4 backend + 3 frontend tests.

### Cycle 56 — teaching plans follow the printed hours *(backend `eea52fb`, AI quality)*
- Real syllabus (NoSQL Databases, 2 pages, 8 modules, 45 printed hours, 96 topics; extraction took 55 s and every module's hours matched the PDF) planned with the real AI for 50-minute classes, 3 a week:
  - the model's plan was discarded because its final revision listed all 96 topics (limit 60) → revision/assessment sessions may now cover the whole course;
  - the model then grouped 45 hours into 26 sessions (its own note admitted it) → each model lecture group is split into as many consecutive classes as its printed minutes need, keeping its grouping, order and objectives, and the plan says how many were split;
  - the syllabus-order fallback packed greedily (79 lecture classes, "needs about 87 sessions") → each run of topics gets exactly the sessions its minutes need.
- Live after the fix: an AI plan of 55 classes inside a 61-class term. 4 new tests. This also explains the old demo note "45 sessions' worth in 32".

### Cycle 57 — teaching PDF fixes *(backend `868640f`)*
- The real AI lesson for class 5 (CAP, ACID & BASE; 11 pages, 2.4 min) printed its Python example with no indentation (Paragraph collapses whitespace) and printed non-breaking hyphens as black boxes ("two■phase"). Code now renders preformatted with long lines wrapped under their own indent (an infinite loop in the first wrap attempt was caught by the test run); both PDF renderers map characters the built-in fonts cannot draw. Re-rendered the real lesson: indentation correct, no boxes. 3 new tests.

### Cycle 58 — slide fixes *(backend `c7d0bc0`)*
- The real AI deck for the same class (14 slides, 3.9 min) was rendered through PowerPoint. Content is accurate and varied (roadmap, diagrams, table, comparison, misconception, case study, questions). Two layout defects: points on a crowded concept slide ran under the takeaway bar, cut mid-sentence; five-step flows broke labels mid-word ("Replicati / on"). Points that do not fit now go to the speaker notes; layered diagrams turn top to bottom when a word would not fit. Re-rendered: both slides clean. 2 new tests (the overflow test fails without the fix).

### Cycle 59 — real recording, notes and student questions (verified, no change needed)
- Real 19-minute browser recording (DSA, BFS) uploaded on the throwaway database: 202 at once, notes ready in 166 s (faster-whisper base on CPU, Gemini for notes). Notes accurate and well structured (5 sections, 5 objectives, 5 Q&A). Draft hidden from the student until approved, visible after.
- Student tutor on the approved lecture: answers in 1–3 s with citations to note sections and the transcript; a follow-up ("And why do we need the visited array in that case?") answered in context; an off-topic question (CAP theorem, from another course the student is not in) answered "I couldn't find this in the notes" with a separately labelled general explanation and no citations. Student course page renders the real notes.

### Cycle 60 — per-person AI allowance *(backend `455ad66`, cost/security)*
- Nothing limited AI requests; one script could spend the shared provider budget. Tutor and companion answers, voice transcription and speech, search answers, flashcard generation, practice-exam creation and grading, question-paper upload and explanations, and lecture scripts count against `AI_REQUESTS_PER_WINDOW` (40 per 10 minutes per person) and answer 429 with `Retry-After` beyond it. Lecture-voice playback is not counted. 2 tests, including one through the real app.

### Cycle 61 — Student view: Revise and Catch-up *(backend `9e502ed`, frontend `8f06063`)*
- Both screens counted the teacher's drafts in Student view. They accept `approved_only=true` (only narrows); Student view passes it. Checked on the way that only a course's own teacher can reach its drafts (no leak). Live: teacher 1 lecture, preview 0 with the "not approved yet" line.

### Cycle 62 — dependency vulnerabilities *(frontend `3f28954`, security)*
- `npm audit`: 13 in production dependencies (1 critical cross-spawn, 6 high including React Router's unauthenticated SSR denial of service and turbo-stream prototype pollution, body-parser DoS). React Router 8.4.0 → 8.5.4 (same major) plus `npm audit fix`: 0 remaining (production and dev). Typecheck, 27 tests, build, and 10 teacher and student pages checked in the browser.
- **Python dependencies not audited:** running `pip-audit` (downloaded with `uvx`) was blocked by the session's permission guard. Run it yourself or allow it.

### Cycle 63 — request ids and error references *(backend `bbd17ff`, operations)*
- Logging was never configured (app INFO lines dropped) and unhandled errors answered a bare "Internal Server Error". Every request now gets an id (the proxy's `X-Request-ID` if it is a plain token), on every log line and response; an unexpected error is logged in full and answered as JSON naming the id as a reference, inside CORS so the website can show it. httpx and similar clients log at WARNING. 5 tests.

### Cycle 64 — tests no longer write into `outputs/` *(backend `f8a2400`)*
- Deck and PDF tests wrote a real .pptx into `outputs/class_materials` on every run (ten today alone). An autouse fixture points `MATERIAL_DIR` at the test's own folder; the suite now leaves the folder unchanged. Today's ten were deleted after checking the demo database does not reference them. **About 49 older orphans remain** from earlier runs (not referenced by the demo database; gitignored); left in place.

### Cleanup after cycles 56–64
- Throwaway database dropped; servers on 8001, 5174 and 8002 stopped; the copies of the recording and syllabus, the test lecture's notes, debug transcript and class materials deleted (copies verified identical to the originals first). Demo API restarted on the final code (no migration needed); demo website restarted after the dependency upgrade.

## Tests run (2026-12-12, end of pass)
- Backend: 609 passed, 9 skipped, 1 deselected (`test_lecture_voice::test_a_language_the_model_cannot_speak_is_refused`, needs `soundfile`, pre-existing).
- Frontend: 27 passed, `tsc` clean, build passes, `npm audit` 0.

## Production-readiness status (2026-12-12)
**Not yet production-ready.** Remaining blockers and gaps, in order:
1. ~~Password recovery~~ done in cycle 65 (both email and administrator links, as the user chose). Email needs an SMTP provider configured at deployment.
2. **External prerequisites** in `DEPLOYMENT.md`: a server, DNS, a paid AI tier (Gemini returned 503/504 several times today under normal load), backups copied off the server, a privacy policy and institution agreement.
3. **Not verified here:** building the API image (disk space), a real HTTPS deployment, a real microphone in a browser, Python dependency audit.
4. Medium: enrolment by email in independent courses reveals names (needs invite-and-accept, a product change); no account deletion or retention policy; no error-tracking service; single API process.

### Cycle 65 — password recovery *(backend `3cf25d0`, frontend `0fdd6f7`, user decision: "Both: email and admin")*
- **Problem:** a person who forgot their password had no way back in.
- **Fix:** "Forgot your password?" emails a one-time link (60 min) over SMTP. The response and its timing are the same whether or not the address has an account, and requests are limited (3 per email, 20 per address in 15 min). Without SMTP it answers 503 and points to the administrator. Owners and administrators can issue a one-time 72-hour link for a plain member from Teaching delivery. No link is issued for anyone who owns or administers any institution, to prevent cross-institution takeover. Links are signed tokens with a purpose-derived key carrying the password stamp: they are single-use, never valid as sign-in tokens, and need no migration. The token travels in the URL fragment; setting the password signs in and ends other sessions.
- **Verified:** 13 new tests, including a real SMTP round trip against a local sink, a failing mail server that is logged without leaking the token, tampered and expired links, a sign-in token used as a link and the reverse, and the admin permission and target rules. In the browser on a throwaway database with a local mail sink, the email arrived, the link opened and showed the account, and the token was removed from the address bar. A mismatched confirmation was refused; saving signed in to the student home. Reuse of the link was refused, the old password got 401 and the new one 200. As owner, the self-reset was refused and a member's link was issued and validated. Bug found and fixed during the check: React's double effect run consumed the token, so the page claimed the link was missing (token now kept in a ref).
- **Demo:** API restarted; with no SMTP configured it gives the "ask your administrator" answer. Throwaway database dropped and test servers stopped.
- **Tests:** backend 622 passed, 9 skipped, 1 deselected; frontend 27 passed, tsc clean, build OK.
- **Note:** dev servers on ports 5174, 5175 and 5176 (started 11–12 Dec, not by this cycle) are still running; left alone.

### Cycle 66 — oversight for heads of department and administrators
- **Problem:** "administration" was one long page. It had no student progress, no view of teachers worth scanning, a concern was sent the moment its button was pressed, and dark mode hid its labels.
- **Access bug found and fixed:** a head of department saw every department on their campus (courses, teachers, concerns). `resolve_scope` adds the department's campus for context and then used it to reach groups. It now uses only campuses held in their own right. Test added with two departments on one campus.
- **New pages:** Progress overview (`/institution`), Teachers, Students, Courses (`/institution/delivery`) and Password help (administrators only). One shared frame resolves the institution from memberships. A plain teacher gets only "Raised with me". Anyone with oversight and no courses lands on the overview after sign-in and is labelled by their real role.
- **Student progress** (`GET /institutions/{id}/delivery/student-progress`): per course, from graded answers on the current syllabus: enrolled, practised in 14 days, how the class splits, weakest topics. Groups only. A course or topic with fewer students than the institution's `min_aggregation_size` (never below 5) is withheld. Naming individual students would reverse this rule and is the user's decision.
- **Also fixed:** a concern could never be raised twice, though the server allows one a day; the page never said a view was limited to a department; owners were listed as teachers with no course; 12.5% read as both 13% and 12%; the chart's middle gridline was labelled 3 at 2.5; two first-visit requests raced to create a profile and one returned 500.
- **Verified in the browser** on a throwaway college (dropped afterwards) as registrar, head of department and teacher, in light and dark, at 1366 and 390 px. A student's and a plain teacher's tokens get empty answers from all three endpoints. A concern with a note reached the teacher.
- **Tests:** backend 860 passed, 9 skipped, 1 deselected before the last one-test addition; `test_shared_state.py` needs `fakeredis[lua]`, which is not installed here. Frontend 27 passed, tsc clean, build OK.
- **Decided (2026-12-16):** student progress stays groups only; heads and administrators never see named students.

### Cycle 67 — sample student progress for demonstrations *(user asked)*
- `scripts/seed_student_progress_demo.py`: the five demo college students answer 20 real questions each, marked by the app's own grader, plus `hod@demo-college.example`. Additive and idempotent. Checked on a throwaway database, then run on the demo database: 10 practice sets, 25 mastery rows, 1 user, 1 membership and 1 role added; every other count unchanged.

### Cycle 68 — a demo course in the middle of its term *(user asked)*
- `scripts/seed_daa_demo.py` and `scripts/demo_daa_content.py`: Design and Analysis of Algorithms under a second teacher (`kavya@demo-college.example`), 18 topics, 30 planned classes, 10 held, 9 recorded with hand-written notes and diagrams, one note awaiting approval, practice by the five demo students. One transaction; does nothing if the course exists.
- Checked in the browser on a throwaway database as teacher, student and head of department, including that the draft note is hidden from students until approved. Then run on the demo database: additions only.
- Not checked: the AI tutor answering from these notes, which needs a paid model call.
