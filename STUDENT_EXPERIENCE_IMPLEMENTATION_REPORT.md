# Student experience: implementation report

Status as of 12 November 2026. The audit that drove this work is in
[STUDENT_EXPERIENCE_IMPLEMENTATION_PLAN.md](STUDENT_EXPERIENCE_IMPLEMENTATION_PLAN.md);
read it first for what already existed and what the architecture is.

**This report covers Phases 0, 1, 2, 3 and 5 of the eight phases in that plan.
Phases 4, 6, 7 and 8 are not implemented.** Section 5 says exactly where each module
stands, and nothing is marked complete that has only a screen or only an endpoint.

## 1. What the audit found

The short version; the plan has the evidence.

* Modules 3 (AI tutor), 5 (PYQ), 6 (flashcards) and 7 (mastery) were already built, and
  modules 4, 8 and 11 partly. They were extended, not rebuilt.
* `Course` and `User` carried no academic context at all — no grade, batch, semester,
  term, subject or target examination. Nothing distinguished a Grade 10 subject from a
  JEE batch from a university course. This was the largest gap.
* The frontend had six routes. Everything a student did lived in one course workspace
  behind nine tabs. There was no home, no notes library and no navigation.
* **Four routers were mounted on the production API with no authentication** —
  `institutions`, `departments`, `faculty`, `students` — returning hardcoded
  `{"message": "Get students"}` payloads, with zero-byte model, service and repository
  files behind them. `notifications` was the same: an empty list to any caller, no auth,
  no storage. `GET /analytics/student`, `/analytics/faculty` and `/analytics/department`
  were the same again.

## 2. Final architecture for this pass

### The academic context

One table, `academic_contexts`, with every academic field nullable, so a school grade, a
coaching batch and a university semester are the same row with different columns filled
in. `segment` is `school`, `coaching`, `college` or `independent`; a `details` JSONB
carries anything the columns do not.

Nothing hardcodes a grade range, a semester number, a board or an examination name.
`SEGMENT_LABELS` maps each segment to what it calls each field, and the API ships those
labels with the data, so the interface says "Grade" to a school student and "Semester" to
a college student with no segment logic in the frontend.

A `Course` may point at a context and so may a student's profile; neither is required, so
every existing row and response is unchanged.

Institutional onboarding, campus and department administration, bulk faculty management
and billing stay out of scope, per the brief. `institution_name` is a name, not a foreign
key, so a student can say where they study without an institution record existing — and
an `institution_id` can be added beside it later without touching student data.

### One request per screen

`GET /api/v1/student/dashboard` builds the whole home screen in one authenticated call,
reusing the services that already own each figure. The alternative — seven sections
calling seven endpoints — would mean seven permission checks, seven round trips and seven
ways to half-load.

### One place that knows the routes

`app/services/student_links.py` holds the student route table, and every link the API
hands the interface is built there. A link therefore cannot outlive the page it names,
which is what keeps the brief's rule against controls that imply features that do not
exist true as the application grows.

## 3. Changes

### Backend files added

| File | Purpose |
| --- | --- |
| `app/models/academic_context.py` | The one shape for all three segments, with per-segment field labels |
| `app/models/student_profile.py` | Academic situation, explanation and reminder preferences, accessibility choices |
| `app/models/student_bookmark.py` | Pointers to notes, lectures, topics and papers |
| `app/models/student_notification.py` | Owned, idempotent notifications with a preference per kind |
| `app/services/academic_context_service.py` | Reading and writing contexts, with the readable set scoped to the user's own courses and profile |
| `app/services/student_profile_service.py` | Profile, preferences and bookmarks, with each bookmark target's permission re-decided on read |
| `app/services/student_notification_service.py` | Collection from recorded events, idempotent delivery, read state |
| `app/services/notes_library_service.py` | Notes across courses with enrolment and approval applied in SQL |
| `app/services/student_dashboard_service.py` | The home screen in one request |
| `app/services/student_links.py` | The student route table |
| `app/schemas/student_experience.py` | Response shapes |
| `app/api/v1/student_home.py` | The `/student` routes |
| `app/services/practice_grading.py` | What a question is, what counts as answering it, and what is deliberately not scored |
| `app/services/practice_selection_service.py` | The five practice modes and adaptive difficulty |
| `app/models/flashcard_deck.py` | A student's own grouping of cards, holding no scheduling state |
| `app/services/flashcard_revision.py` | The four grades, derived card states, and the counted streak |
| `alembic/versions/e17b5a3c8d42_add_flashcard_decks.py` | One additive revision |
| `alembic/versions/d93c6b4e07a1_add_student_experience.py` | One additive revision |

### Backend files changed

| File | Change |
| --- | --- |
| `app/models/course.py` | Nullable `academic_context_id` and its relationship |
| `app/models/__init__.py` | Registered the four new models |
| `app/api/v1/notifications/router.py` | **Rewritten.** Authenticated, owned, with read state, replacing the placeholder |
| `app/api/v1/analytics/router.py` | Removed the three unauthenticated stub routes; the real `learning-progress` route is untouched |
| `app/api/v1/router.py` | Unmounted the four placeholder routers; mounted the student router |
| `app/services/practice_exam_service.py` | Modes, kinds, adaptive difficulty, per-kind marking, richer explanations, self-ratings |
| `app/schemas/practice_exam.py` | Per-kind marking schemes, validated before anything is stored. Every added field is optional, so an older client still validates |
| `app/services/question_mapping_service.py`, `student_progress_service.py`, `learning_progress_service.py`, `flashcard_service.py` | Read graded answers through `practice_grading` so an unmarked question is never counted as a mistake |
| `app/services/topic_mastery_service.py` | Review asks about the retained fraction, not the absolute estimate (see section 3a) |
| `app/services/flashcard_service.py`, `app/models/flashcard.py` | Deck management, deck and stage filtering, grades, the schedule preview and the revision queue |
| `app/schemas/flashcard.py`, `app/api/v1/flashcards.py` | Decks, grades, states and the queue. Every added field is optional, so the old review shape still validates |

### Backend files removed

Fourteen zero-byte files and four placeholder router packages, none of which anything
referenced:

* `app/models/{institution,department,faculty,student,recording}.py`
* `app/services/{institution,department,faculty,student,notification}_service.py`
* `app/repositories/{institution,department,faculty,student}_repository.py`
* `app/api/v1/{institutions,departments,faculty,students}/`

This removes seven unauthenticated endpoints from the production API. It is not a step
towards institution administration, which stays out of scope; it is the removal of
scaffolding that implied features which did not exist.

### Frontend files added

| File | Purpose |
| --- | --- |
| `app/lib/api/student.ts` | Typed client for the student routes |
| `app/components/workspace/student-shell.tsx` | The application shell: grouped sections, breadcrumbs, mobile drawer, empty and skeleton states |
| `app/routes/dashboard.tsx` | Home |
| `app/routes/notes-library.tsx` | Notes across courses, searchable and filterable |
| `app/routes/note.tsx` | One set of notes, with save and PDF |
| `app/routes/bookmarks.tsx` | Saved material |
| `app/routes/progress.tsx` | Understanding across courses |
| `app/routes/notifications.tsx` | Notifications with read state |
| `app/routes/profile.tsx` | Profile, academic context, preferences, accessibility |
| `app/student.css` | The shell's styles, on the existing design tokens |

### Frontend files changed

| File | Change |
| --- | --- |
| `app/routes.ts` | `/workspace` is now the dashboard; the course list moved to `/workspace/courses`; seven new routes |
| `app/routes/workspace.tsx` | Became the My Courses page inside the student shell, exporting its list for reuse |
| `app/components/workspace/course-workspace.tsx` | Honours `?tab=` and `?topic=`, so a recommendation lands on the thing it named |
| `app/lib/api/client.ts` | Added `patch` |
| `app/lib/api/academic.ts` | Added a single-note getter |
| `app/root.tsx` | Imports `student.css` |
| `app/components/workspace/practice-studio.tsx` | Modes, kinds, adaptive difficulty, the plan preview, per-kind answer inputs, and a review that distinguishes unmarked from wrong |
| `app/lib/api/practice-exams.ts` | Typed for all seven kinds and the new routes |
| `app/components/workspace/flashcard-workspace.tsx` | The revision queue dashboard, deck management and filing, stage filtering, and four grades showing their real intervals |
| `app/lib/api/flashcards.ts` | Typed for decks, grades, states and the queue |

## 3a. Phase 3: the exam preparation studio

Delivered after the Phase 1 report above. **No migration was needed**: every change fits
inside the JSONB payloads that already existed, so the schema is untouched and the
database stayed at `d93c6b4e07a1`.

### Per-question difficulty

Difficulty was a property of the exam row, which meant a mixed set could not exist and a
difficulty-weighted mastery estimate could only ever see one level per submission. A
question may now carry its own `difficulty`; one without it inherits the exam's, which is
what every stored question does. `question_difficulty()` is the only thing that decides
this, and the mastery engine reads it per attempt, so a hard question answered correctly
now counts for more than an easy one *within the same set*.

The exam row keeps its column, set to the most demanding level the set actually contains,
so the list screen never understates a set.

### Seven question kinds, and an honest line between them

`app/services/practice_grading.py` is the single place that knows what a question is and
what counts as answering it. Five kinds are **auto-graded**, because the system holds the
right answer: single choice, multiple select, true or false, a number within a tolerance,
and a blank with accepted spellings. Multiple select requires every right option and no
wrong one — partial credit would need a marking scheme nobody supplied. Blanks are
matched after folding case, accents, punctuation and whitespace.

Two kinds are **open response**: short and long answers. These are **not scored**, and
that is the point. Nobody has supplied a marking scheme, and a model's opinion of a
paragraph is not a grade — the brief forbids presenting one as such. Instead the student
gets the model answer to compare against, a deterministic word-overlap hint about which
rubric points their wording does not appear to touch (labelled as exactly that, since it
can be wrong in both directions), and a four-point self-rating that is recorded as
*theirs*. An open response contributes **nothing** to topic mastery, and its self-rating
never becomes a mark or moves the score.

`correct` is therefore `true`, `false`, or **`null`** — and `null` carries real weight. It
means "not marked", which covers both an unanswered question and an open response.
Neither is a mistake. Every consumer was changed to ask `was_correct()` rather than read
the field, because `bool(None)` would have quietly counted both as wrong:

| Consumer | Now |
| --- | --- |
| `question_mapping_service.student_attempts` | Skips anything unmarked, so mastery sees only scored answers, and reads per-question difficulty |
| `student_progress_service.topic_signals` | Counts open responses under a new `open_responses` signal, not as unanswered and not as incorrect |
| `learning_progress_service.aggregate_activity` | An answered open response counts as activity but is neither correct nor incorrect |
| `flashcard_service.priority_topics` | `is_incorrect()`: a marked, answered, wrong question. Nothing else ranks a topic as missed |
| `practice_exam_service.grade` | Produces it, one entry per question, in question order |

That positional alignment between `questions` and `feedback` is load-bearing — three
services zip the two to find which topic an answer belonged to — so open responses stay
in `feedback` as unmarked entries rather than being left out and shifting every later
answer onto the wrong question.

`score` and `total` now count only the questions that were marked, so a score is never
reported out of a denominator containing questions nobody scored.

### Five practice modes

`app/services/practice_selection_service.py` chooses topics from facts already recorded.

| Mode | Chooses |
| --- | --- |
| `topics` | The ones you name. The original behaviour, unchanged |
| `unit` | Every topic in one unit, in syllabus order |
| `weak_topics` | Only topics your own answers show you are struggling with, weakest first |
| `mixed` | Weak topics, then ones you have shown and might have lost, then ones never assessed |
| `full_syllabus` | An even sample across the whole syllabus |

`weak_topics` refuses rather than inventing: with no evidence it returns 422 saying so,
because a topic nobody has assessed is not weak. Every chosen topic arrives with the
counts that chose it, and no reason asserts that a topic is difficult or important —
neither is in the data.

### Adaptive difficulty

With `difficulty: "adaptive"`, each topic's level comes from that topic's mastery row:
no evidence or thin evidence starts easy, `learning` stays easy, `developing` and
`proficient` sit at medium, and only `strong` steps up to hard. A high score on one or two
questions never steps up, which is the same refusal the mastery model already makes.

`POST /practice-exams/plan` shows all of this *before* anything is generated: which topics,
at which difficulty, and the evidence for each. It is read-only, calls no model and stores
nothing.

### A correction this phase made to Phase 2

Writing the mode tests surfaced a conflation in the mastery code from the previous pass.
`due_for_review` compared *estimated retention* — the decayed fraction multiplied by what
was demonstrated — against a 0.7 threshold. A topic demonstrated at 60% therefore sat
below that line permanently and read as "due for review" forever, mixing *never knew it
well* with *has forgotten it*.

Review now asks about the **retained fraction** alone, which is the decay by itself and
independent of the level reached. A topic shown moments ago is never due, whatever it
scored; a topic genuinely left alone becomes due. `retained_fraction` is reported beside
`estimated_retention` so both are visible, and weakness is still reported as weakness by
category. Two tests in `tests/test_topic_mastery.py` hold the distinction.

## 3b. Phase 5: flashcards and revision

Delivered after Phase 3. It needs **one additive migration**, `e17b5a3c8d42`, and unlike
every earlier one this is **not optional** — see section 8.

### Decks, which organise and nothing else

`flashcard_decks` is one table: a name, an optional description, an owner and a course.
`flashcards.deck_id` is nullable, with no default and no backfill, so every existing card
arrived in the unfiled pile and nothing had to be sorted for the feature to exist.

The design rule is that a deck holds **no scheduling state**. Ease, repetitions, interval
and due date stay on the card, so moving a card between decks, or deleting a deck
entirely, cannot change when it next comes up. Deleting a deck sets its cards'
`deck_id` back to NULL and keeps every card and every review; a student tidying their
decks has not asked to lose their history. Two tests hold this: one asserts the full SM-2
tuple is byte-identical across a move, and the foreign key is `ON DELETE SET NULL` rather
than `CASCADE` so the database agrees.

The unfiled pile is reported as `id: null` and named "Not in a deck". It is not a deck and
does not pretend to be one.

### The four grades, over the scheduler that was already there

Students rate a recall Again, Hard, Good or Easy — the four buttons every
spaced-repetition tool they have used offers. These map onto SM-2 ratings 1, 3, 4 and 5,
which is what `sm2()` has always taken, so **the algorithm is untouched**: the same
function, unchanged, that the mastery engine replays. Only the words changed.

`ReviewRequest` takes either a `grade` or the raw 0-5 `rating`, exactly one of them. A
client that was sending ratings keeps working, and a new one never has to know SM-2
numbering. Review history reports the grade a stored rating stands for, and `null` where
there is none — reviews recorded before grades existed used the full range, and a rating
of 2 is reported as having no exact grade rather than being rounded to the nearest.

`GET /flashcards/{id}/schedule` previews what each grade would do, computed by calling
`sm2` itself rather than approximating it, so the preview cannot drift from what actually
happens. The review buttons show the real interval each grade would set.

### Card states, derived rather than stored

New, learning, young, mature, relearning — worked out from the card's own `review_count`,
`repetitions` and `interval_days`. There is no state column, so none can drift out of step
with the schedule it is supposed to describe.

The case that matters is **relearning**: a card that lapsed has `repetitions` back at
zero, and calling it `new` would lose the fact that it has history. It is reported as
relearning, which is what it is.

### A streak that is counted, not encouraged

Consecutive days with at least one recorded review, from this student's own review rows in
their own time zone. The honest cases are the ones to look at:

* No reviews at all: zero, and the screen says "No reviews recorded yet, so there is no
  streak to show." Nothing is invented to motivate.
* Reviewed last night but not yet today: the run still stands. Not opening the app before
  breakfast has not broken anything.
* A gap of two days or more: the current run is zero. The longest run is still reported,
  as history, rather than the gap being bridged.

A day on which nothing was reviewed is never counted, and `review_days` resolves each
review into the student's own time zone, so a late-night session lands on the day it felt
like rather than the UTC day.

### The revision queue

`GET /flashcards/queue` reports what is due now, what is overdue, the count in each state,
the streak, and what is due per deck. Every figure is counted from this student's own cards
and reviews. The flashcard workspace opens with it, and the deck list shows per-deck
counts and stages beside each name.

### A defect this phase fixed

`tests/test_student_progress.py` compared a deadline built from the local `date.today()`
against a service that measures from `datetime.now(UTC).date()`. It passed for most of the
day and failed for the hours when the local and UTC dates differ — which is precisely when
the suite was run, as the clock rolled over mid-session. The test now measures from UTC,
matching the service. It was a latent flake in the test, not a fault in the deadline
calculation.

## 4. API

Every route requires a bearer token. **No student-facing path takes a student
identifier**, so there is no URL to edit to read another student's work; a test asserts
this of the router itself rather than of each route.

| Method and path | Who | Purpose |
| --- | --- | --- |
| `GET /api/v1/flashcards/queue` | The cards' owner | What is due, the count in each state, and the streak actually recorded |
| `GET /api/v1/flashcards/decks` | The decks' owner | This student's decks, plus the cards not filed into one |
| `POST /api/v1/flashcards/decks` | Authenticated user | Create a deck |
| `PATCH /api/v1/flashcards/decks/{id}` | Its owner only | Rename a deck |
| `DELETE /api/v1/flashcards/decks/{id}` | Its owner only | Delete the grouping. The cards stay, unfiled, with their schedules untouched |
| `POST /api/v1/flashcards/file` | The cards' owner | Move cards between decks. Scheduling is not touched |
| `GET /api/v1/flashcards/{id}/schedule` | The card's owner | What each grade would do, computed by the scheduler itself |
| `POST /api/v1/practice-exams/plan` | Enrolled student or owning teacher | What a mode and difficulty would ask about, and why. Read-only; calls no model |
| `POST /api/v1/practice-exams/{id}/self-rating` | The set's owner | Record the student's own read of one open response. Not a mark |
| `GET /api/v1/student/dashboard` | Authenticated user | The whole home screen in one request |
| `GET /api/v1/student/profile` | Authenticated user | Profile, academic context, enrolled courses, preferences |
| `PATCH /api/v1/student/preferences` | Authenticated user | Explanation style, reminders, accessibility. Rejects unknown fields |
| `PUT /api/v1/student/profile/academic-context` | Authenticated user | Choose your grade, batch or semester |
| `GET /api/v1/student/academic-contexts` | Authenticated user | Contexts reachable through your courses or profile |
| `GET /api/v1/student/academic-contexts/labels` | Authenticated user | What each segment calls each field |
| `POST /api/v1/student/academic-contexts` | Authenticated user | Describe a situation |
| `PATCH /api/v1/student/academic-contexts/{id}` | Its creator only | Change one |
| `PUT /api/v1/student/courses/{id}/academic-context` | Owning teacher only | Point a course at a context |
| `GET /api/v1/student/bookmarks` | Authenticated user | Your saved material |
| `POST /api/v1/student/bookmarks` | Authenticated user | Save something you may open |
| `DELETE /api/v1/student/bookmarks/{id}` | Its owner only | Remove one |
| `GET /api/v1/student/notes` | Authenticated user | Notes across your courses, with filters |
| `GET /api/v1/student/notes/facets` | Authenticated user | What you can filter by |
| `GET /api/v1/student/courses/{id}/lectures` | Enrolled student or owning teacher | Lectures, and whether their notes are readable |
| `GET /api/v1/notifications` | Authenticated user | Your notifications, refreshed before listing |
| `POST /api/v1/notifications/{id}/read` | Its owner only | Mark read |
| `POST /api/v1/notifications/read-all` | Authenticated user | Mark all read |

Unchanged contracts: everything in [SYLLABUS.md](SYLLABUS.md),
[STUDENT_INTELLIGENCE.md](STUDENT_INTELLIGENCE.md) and [MASTERY.md](MASTERY.md), plus the
practice exam, flashcard, study planner, question paper, conversation, note, lecture and
course routes.

## 5. Where each module stands

| Module | State | What is there, and what is not |
| --- | --- | --- |
| 1. Home dashboard | **Done** | Academic context, continue learning, today's plan, progress, weak topics, upcoming, recommendations, notifications — one endpoint, one screen, with empty states that say what is absent |
| 2. My Learning | **Partly done** | My Courses, Course Detail, Notes Library, a note reader and bookmarks are built. **A lecture detail page of its own and transcript search are not**; lectures are still read inside the course workspace |
| 3. AI tutor | **Pre-existing, not extended** | Course-scoped grounded answers with citations and four styles already worked. Lecture- and topic-scoped context, and the hint and self-test modes, are Phase 3 |
| 4. Exam preparation | **Done** | Per-question difficulty, seven question kinds, five practice modes, adaptive difficulty, a plan preview, and explanations that say why the chosen answer was wrong. Short and long answers are deliberately *not scored* — see section 3a |
| 5. PYQ intelligence | **Pre-existing, not extended** | Upload, extraction, topic matching and trend analysis already worked. Reviewing uncertain mappings and attempting papers are Phase 4 |
| 6. Flashcards | **Done** | Decks that never touch scheduling, the four-grade rating over the existing SM-2, derived card states, a counted streak, and the revision queue. Image-based cards are not built — see the limitations |
| 7. Mastery intelligence | **Done** | Delivered in the preceding pass; see [MASTERY.md](MASTERY.md). Surfaced here through the dashboard and the Understanding page |
| 8. Study planner | **Pre-existing, not extended** | Goals, sessions and replanning already worked. Exam schedules, personal tasks and adaptive rescheduling are Phase 6 |
| 9. Assessment centre | **Not implemented** | Phase 7. Personal practice exists; a mock test distinct from it does not |
| 10. AI viva | **Not implemented** | Phase 7 |
| 11. Progress and insights | **Partly done** | The Understanding page and day-by-day activity exist. Accuracy and mastery over time are Phase 8 |
| 12. Profile, preferences, notifications | **Done** | All three, replacing the placeholder notification router |

## 6. Security and privacy

| Measure | Where |
| --- | --- |
| No student identifier in any student-facing path | Asserted over the router in `tests/test_student_permissions.py` |
| Every route authenticated | Every route in the new router is exercised without a token and must refuse |
| Course permission at the boundary *and* in the query | `get_course_for_user` in the route, plus enrolment in SQL in `visible_notes` |
| Approved notes only, for students | `Note.status == APPROVED` in `visible_notes` and in `resolve_target`; no filter combination relaxes it |
| Bookmarks re-check permission on read | `resolve_target` decides again from enrolment and approval, so a bookmark cannot reach a withdrawn note. Unresolvable ones are counted, not listed |
| Notifications are owned | Every query built from the token holder's id; someone else's id is 404, not 403, because confirming existence would already leak it |
| Preferences never decide access | A test reads the note library's source and fails if any preference field appears in it |
| Preference updates reject unknown fields | `extra="forbid"`, so a column name cannot be smuggled into an update |
| Readable is not writable | A student in a course can read its academic context; only the creator may change it |
| Seven unauthenticated endpoints removed | The four stub routers and three analytics stubs |

One gap this work found and fixed: `/student/notes` and `/student/courses/{id}/lectures`
originally checked course permission only inside their service. A test monkeypatching the
service caught it, and the check now also runs at the route, which is the convention every
other course-scoped route here follows.

## 7. Frontend routes

| Path | Page |
| --- | --- |
| `/workspace` | Home dashboard |
| `/workspace/courses` | My courses |
| `/workspace/courses/:courseId` | Course workspace, now addressable by `?tab=` and `?topic=` |
| `/workspace/courses/:courseId/prepare` | Teacher lecture preparation |
| `/workspace/notes` | Notes library |
| `/workspace/notes/:noteId` | Note reader |
| `/workspace/bookmarks` | Saved |
| `/workspace/progress` | Understanding |
| `/workspace/notifications` | Notifications |
| `/workspace/profile` | Profile and preferences |

Navigation is grouped — Home, Learn, My progress, Account — with a note saying that
practice, flashcards and planning live inside each course, where the syllabus is, rather
than pretending they are elsewhere.

Below 820 px the navigation becomes a drawer rather than a squeezed column, so the layout
is reorganised instead of shrunk. The three accessibility preferences the profile offers
are applied through data attributes on the shell root and honoured by the stylesheet, so
each one changes something.

## 8. Database migration

One additive revision, `d93c6b4e07a1`, creating `academic_contexts`,
`student_profiles`, `student_bookmarks` and `student_notifications` — 14 `CREATE`
statements — plus the single change to an existing table: a nullable
`courses.academic_context_id` with no default and no backfill, and its foreign key.
No row is read, rewritten or removed, so every existing row count is unchanged.

```powershell
python -m alembic heads
python -m alembic upgrade c5f2a9d14b76:head --sql | Out-File -Encoding utf8 .\student-experience-upgrade.sql
```

```powershell
python -m alembic upgrade head
```

**Applied to the local `academic_ai` database on 12 November 2026**, taking it from
`c5f2a9d14b76` to `d93c6b4e07a1`. Row counts before and after were identical for every one
of the twenty-four existing tables (17 users, 8 courses, 10 lectures, 10 notes, 10
transcripts, 70 syllabus topics, 7 units, 2 syllabus documents, 259 syllabus mappings, 22
RAG chunks, 6 enrolments, 2 conversation threads, 4 messages, 1 practice exam, and the
empty flashcard, paper, plan, topic-link, mapping and mastery tables). The four new tables
were created empty with their indexes, check constraints and unique keys, and `courses`
gained `academic_context_id` with **all eight existing rows NULL** — the column is
additive and nothing was backfilled.

Applying it let the opt-in PostgreSQL workflow run for the first time, and it caught a
bug in this pass's own code: `rowcount` on a multi-row `INSERT ... ON CONFLICT DO NOTHING`
comes back as `-1` with this driver, so notification delivery reported a negative count
instead of how many rows it had added. Delivery and "mark all read" now count the rows
`RETURNING` names, which is exact and does not depend on driver semantics. The behaviour
being counted was always correct — nothing was delivered twice — but the number reported
was wrong.

Downgrade drops the four tables and the column. `student_profiles` loses preferences and
`student_bookmarks` loses saved pointers, both of which a student would have to set again;
`student_notifications` rebuilds itself on the next refresh.

### Phase 5: `e17b5a3c8d42`, which is required rather than optional

One additive revision creating `flashcard_decks` — five `CREATE` statements — plus the
single change to an existing table: a nullable `flashcards.deck_id` with no default and no
backfill, and its foreign key, `ON DELETE SET NULL` so deleting a deck never deletes a
card. No row is read, rewritten or removed.

**Unlike every earlier revision in this work, this one is not optional.** The earlier ones
added tables, so an un-migrated database simply had no new feature. This one adds a column
to an existing table, which means the model and the schema disagree about `flashcards`:
against a database without `deck_id`, **every** flashcard query fails with
`UndefinedColumn`, including the ones that worked before. Two opt-in PostgreSQL tests
demonstrate exactly that.

On the local database the practical blast radius is nil, because `flashcards` holds no
rows. On any database with cards, flashcards are unavailable between deploying this code
and applying this revision.

```powershell
python -m alembic upgrade d93c6b4e07a1:head --sql | Out-File -Encoding utf8 .\flashcard-decks-upgrade.sql
python -m alembic upgrade head
```

Downgrade drops the table and the column. Decks and which card was in which are lost;
every card, every review and every schedule survives, because none of that lives on a
deck.

## 9. Tests

```
python -m pytest -q
251 passed, 9 skipped
```

With the integration flag set, this requires migration `e17b5a3c8d42` to be applied
first: the model expects `flashcards.deck_id`, so against a database without it every
flashcard query fails. See section 8.

Up from 160 passed, 8 skipped before any of this work. The four remaining skips with the integration flag set are
the pre-existing opt-in Tesseract OCR and Docling download suites. Added 34 tests, in two
files:

* `tests/test_student_experience.py` (26) — one shape describing a grade, a batch and a
  semester with the right words for each; every segment labelling every field; a context
  with nothing filled in still valid; unknown segments refused; readable-but-not-writable
  contexts; preferences never appearing in the access decision; styles matching what the
  tutor accepts; only known preference fields writable; a student unable to bookmark an
  unapproved note that their teacher can read; bookmarks with vanished material counted
  but not listed; every notification kind having a preference; a silenced kind producing
  nothing; another student's notification being 404; delivery carrying its own conflict
  clause; one pass capped; a failed refresh not breaking the page; a student with no
  course told so rather than shown zeroes; weak topics describing only topics with
  evidence, with reasons that are counts rather than judgements; the dashboard never
  importing the coverage service; a planned session marked as the student's own; and
  every link naming a real route.
* `tests/test_student_permissions.py` (8) — no student identifier anywhere in the router's
  paths; every route refusing an anonymous caller; the dashboard and the note library
  asked only about the token holder; an unenrolled student refused before any query runs;
  only the owning teacher able to relabel a course; and preference updates rejecting both
  an unsupported style and an unknown field.
* `tests/test_student_experience_postgres.py` — opt-in, and now running against the
  migrated database: three segments side by side on one shape, a draft note unreachable
  through both the library and the bookmark route, repeat bookmarking updating rather than
  duplicating, notification delivery idempotent across four passes, a silenced kind adding
  nothing while keeping what was already sent, and two students' dashboards sharing course
  material but none of each other's personal rows. This is the test that caught the
  `rowcount` bug described in section 8.

Phase 3 added `tests/test_practice_studio.py` (31): a stored question with no kind still grading exactly as it did and inheriting the exam's difficulty; a question's own difficulty overriding it; each kind marked by its own rule, including multiple select needing every right option and no wrong one, numeric tolerance, and blanks folded for case, accents and punctuation; an open response reported as unmarked rather than wrong, with rubric coverage and no score; the score denominator excluding what nobody marked; only a marked, answered, wrong question counting as incorrect; open responses never becoming mastery attempts while each attempt carries its own difficulty; adaptive difficulty starting easy with no evidence and stepping up only on strong evidence, with reasons that state counts rather than judgements; weak-topic selection excluding the unassessed and refusing when there is no evidence; a generated question refused unless it carries a marking scheme its kind can use; and a self-rating refused on a marked question and never changing a score. `tests/test_practice_exam.py` was rewritten around the wider contract, and two tests in `tests/test_topic_mastery.py` hold the weak-versus-forgotten distinction.

Phase 5 added `tests/test_flashcard_revision.py` (22): every grade mapping onto the scheduler the mastery engine replays, with Again a lapse and the other three increasing passes; a grade and its rating being the same review; a stored rating with no exact grade reported as unknown rather than rounded; a review saying how it went exactly once, with the old rating-only shape still valid; Again resetting progress and the others not; the preview matching `sm2` call for call; a card new until reviewed and *relearning* rather than new after a lapse; states following the interval; state counts covering every card once; a card reporting whether it is due and by how much, with `null` rather than zero when it is not overdue at all; no streak at all for a student who has reviewed nothing; a streak that still stands when yesterday was the last review; a gap breaking the run while the longest is kept as history; review days resolved in the student's own time zone; the queue separating due-today from overdue and grouping by deck; filing leaving the full SM-2 tuple identical; a card refused a deck in another course; unfiling needing no deck; filing refused when a card is not the student's own; and another student's deck simply not found.

Frontend `npm run typecheck` and `npm run build` both pass.

## 10. Known limitations

* **Phases 4, 6, 7 and 8 are not implemented.** Section 5 lists what that means per
  module. The biggest absences are the mock test lifecycle, the AI viva, and the
  extensions to PYQ and study planning.
* **Image-based flashcards are not built.** The brief asks for them where the source
  material supports it, and the notes pipeline stores no images to draw from, so
  there is nothing to make a card out of. Building the card type without an image
  source would be a control that implies a feature which does not exist.
* A deck is flat. There are no nested decks and no sharing a deck with another
  student.
* The streak counts any day with at least one review. It does not know whether the
  student cleared their queue that day, so it measures showing up rather than
  finishing.
* Card states use fixed thresholds of seven and twenty-one days, in
  `flashcard_revision`. They are not yet in configuration like the mastery
  thresholds are.
* Short and long answers are never scored, by design. A student who wants a mark on
  one will not get it, and the rubric hint is word overlap, so a correct answer in
  different words can show as missing. This is stated on screen.
* Adaptive difficulty has three levels, because that is what the generator accepts.
  It cannot ask for something between medium and hard.
* A practice set is still generated in one call and fixed from then on. Difficulty
  does not move *within* a sitting in response to how it is going.
* Question kinds are requested, not guaranteed: the model is asked for a mix and the
  result is validated, so a set may lean towards one kind. A malformed question is
  refused outright rather than stored.
* The notes library's search is a plain `ILIKE` over the note title, the lecture title and
  the stored content. It is not semantic, and it does not claim to be — the AI tutor's
  retrieval is what reasons over material.
* Notifications are collected when a student reads them rather than pushed. Nothing is
  delivered while a student is away, and there is no email or device channel.
* Notification collection reads the most recent material per course rather than a change
  feed, so a student joining a course with a long history is told about its recent notes.
  The per-pass cap keeps that bounded.
* A lecture detail page does not exist yet; lecture bookmarks and notifications link to
  the course workspace's materials tab, which is where lectures are read today.
* `study_reminders` covers both plan reminders and examination notices, because the
  planner has no separate reminder concept yet.
* The dashboard is one request, but it is several queries inside that request. It is
  bounded by the student's course count and has not been profiled against a large cohort.

## 11. Recommended next steps

In the plan's order, and in the order that unblocks the most:

1. **Phase 7's mock test, as its own concept.** Personal practice and a formal assessment
   must not share a table, or a practice score becomes an academic grade. A `mock_tests`
   and `mock_test_attempts` pair with a resume and expiry lifecycle keeps them apart.
   Phase 3 already supplies what its results page needs: per-question difficulty, kinds,
   and topic attribution through the mastery mappings.
2. **Phase 4's uncertain-mapping review**, which is the same shape as the question-to-topic
   approval already built for mastery and can reuse its provenance model. The PYQ module
   can also now reuse the question kinds, so an extracted paper question becomes a
   practisable one rather than only a reference.
3. **A lecture detail page**, which completes Module 2 and gives the lecture links a
   destination of their own.
4. **Difficulty-wise and accuracy-over-time reporting** (Phase 8), which per-question
   difficulty has now made possible and which nothing currently surfaces.

### Towards institution architecture

Nothing in this pass builds institution administration, and the student data model is
positioned so that it can be added without a rewrite:

* `academic_contexts.institution_name` is a name. Adding a nullable `institution_id`
  beside it, and backfilling by name where an institution is created, touches no student
  row.
* `segment` already distinguishes the three worlds, so institution-level settings can hang
  off a context without the student side learning about them.
* `owner_id` records who described a context, which is the hook for later transferring one
  to an institution rather than a person.
* Contexts are many-to-one from courses, so a department or a batch can become a context
  with a parent without changing how a course points at one.
* Teacher aggregates already enforce a minimum sample size (see
  [MASTERY.md](MASTERY.md)); institutional analytics must inherit that rule rather than
  weaken it, and must never become a reason to relax student-level privacy.
