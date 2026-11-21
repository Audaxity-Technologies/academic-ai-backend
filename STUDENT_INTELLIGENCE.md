# Student learning on top of syllabus intelligence

This guide covers the student layer that builds on the syllabus system described in
[SYLLABUS.md](SYLLABUS.md). The syllabus module is a dependency here: topics, versions,
mappings and coverage keep their existing owners, and nothing in this layer re-parses a
PDF, re-embeds a syllabus or re-maps a lecture.

`docs/STUDENT_INTELLIGENCE_SUMMARY.md` is a planning document from an earlier pass. Its
feature matrix describes intentions, not the code, and it lists features (viva practice,
study groups, multilingual notes, calendar and notification integrations) that do not
exist in this repository. Read this file and the source instead.

## 1. What was already built

Verified against the code, not the planning documents:

| Area | Where it lives | State |
| --- | --- | --- |
| Study companion (threaded Q&A over approved material) | `app/services/conversation_service.py`, `app/api/v1/conversations` | Working |
| Syllabus-aware practice exams | `app/services/practice_exam_service.py` | Working. Topics come from the active version, questions store `topic_id` and the lecture passages cited |
| Previous-year question intelligence | `app/services/question_paper_service.py` | Working. Verbatim extraction, pgvector topic matching above 0.65 similarity, page and paper references, repeat and frequency analysis |
| Flashcards with SM-2 scheduling | `app/services/flashcard_service.py` | Working |
| Study planner | `app/services/study_plan_service.py` | Working |
| Learning analytics | `app/services/learning_progress_service.py` | Working for day-by-day activity |
| Resource discovery | `app/services/education_resources.py` | Working for the configured providers |
| Student workspace | `audaxity_frontend/app/components/workspace/*` | Tabs for each of the above |

Requirement 2 (syllabus-aware quizzes) and requirement 4 (PYQ integration) of the brief
were already satisfied, so they were left alone. Generated questions and extracted paper
questions record their `topic_id` inside their JSONB payload rather than in a join table;
that is queryable, already used by the analytics code, and changing it would rewrite
stored student work for no behavioural gain.

## 2. What this pass added

### Topic continuity across syllabus versions

Confirming a version materialises new topic rows with new UUIDs. Student work keeps the
UUIDs it was created against, which is what preserves its history, but it then looks
unrelated to the active syllabus. `syllabus_topic_links` records which new topic each
superseded topic became:

- Built during `POST /syllabus/{document_id}/confirm`, from the previously active version
  to the new one, inside a savepoint. A failure is logged and activation still succeeds.
- An unambiguous identical title links at similarity 1.0. Otherwise the nearest topic
  embedding links, and only at 0.78 cosine similarity or better. Below that the topic is
  reported as retired rather than attached to the wrong successor.
- Repeated confirmation inserts nothing new (`ON CONFLICT DO NOTHING`).
- Chains resolve transitively, so v1 work resolves through v2 into v3, up to ten hops,
  and cycles terminate.

Resolution happens at read time in `app/services/syllabus_continuity_service.py`. No
flashcard, exam, paper or plan row is rewritten. Each topic reference resolves to one of
four standings: `current`, `superseded` (the successor is named), `retired` (no successor
in this version), or `manual` (a topic outside document versioning).

Consequences for the student's saved work:

- Flashcards: filtering by a topic also returns cards created against that topic's earlier
  UUIDs, and every card reports its `syllabus_status` and `current_topic_id`.
- Practice answers, flashcard reviews and extracted paper questions recorded against a
  superseded topic count towards the topic it became, flagged with
  `includes_superseded_work`.
- Study goals report each target's standing and a `superseded_targets` count. Retargeting
  is opt-in: `POST /study-planner/goals/{id}/replan` with `"retarget": true` moves future
  sessions to the current topics and keeps minutes already completed credited to them.
  Completed sessions keep their original topic UUID.
- `GET /courses/{course_id}/syllabus/continuity` reports what the student has worked on
  that the active version no longer contains.

### Mastery reported beside coverage, never derived from it

`app/services/student_progress_service.py` keeps the two measures apart:

- **Teaching coverage** comes from the existing coverage service, unchanged.
- **Mastery** comes only from the student's own practice: answered practice questions and
  flashcard recalls for that topic.

```
attempts = answered practice questions + recorded card reviews
score    = (correct answers + successful recalls) / attempts

attempts == 0                      → unassessed
score < 0.5                        → struggling
score < 0.8, or attempts < 3       → developing
score >= 0.8 and attempts >= 3     → mastered
```

A topic taught in every lecture stays `unassessed` until the student answers something
about it. A high score on one or two answers reports as `developing`, because two answers
are not evidence of mastery. `GET /courses/{course_id}/student-progress` returns the two
as separate `teaching` and `mastery` blocks at course, unit and topic level; no field
mixes them.

### Revision priorities from recorded activity

`GET /courses/{course_id}/revision-plan` ranks what to revise next. The score is
deterministic and every component is an observed fact:

| Signal | Weight |
| --- | --- |
| Mastery `struggling` / `developing` | 40 / 25 |
| Taught but never practised | 12 |
| Incorrect practice answers | 4 each, capped at 5 |
| Flashcards overdue | 3 each, capped at 5 |
| Failed flashcard recalls | 2 each, capped at 5 |
| Questions in the student's uploaded papers | 3 each, capped at 5 |
| Lectures covered the topic only partly | 6 |
| Coverage evidence flagged for review | 3 |
| Nearest goal deadline within 14 days | multiplies the total by up to 1.5 |

Each recommendation carries its `reasons` as plain statements of those counts and
`suggested_actions` drawn from them. Nothing claims a topic is difficult or important:
that is not in the data. Topics with no teaching evidence and no student work are listed
separately as `waiting_for_lecture` rather than recommended for revision, ordered by how
often they appear in the student's past papers.

The study planner uses the same signals to order a generated schedule, replacing the
earlier rule that looked only at repeated quiz misses.

## 3. API endpoints

All paths are under `/api/v1` and use the existing Bearer token. Each one checks course
access with `get_course_for_user`, and every query is scoped to the authenticated
student's own rows, so one student cannot read another's practice by guessing UUIDs.

| Method and path | Purpose |
| --- | --- |
| `GET /courses/{course_id}/student-progress` | Teaching coverage and this student's mastery, as separate metrics, per unit and topic |
| `GET /courses/{course_id}/revision-plan` | Ranked revision recommendations with reasons, plus topics waiting for a lecture |
| `GET /courses/{course_id}/syllabus/continuity` | This student's work that belongs to a superseded or retired topic |

All three accept `?version_id=<uuid>` for a confirmed version or `?legacy=true` for manual
topics, matching the existing coverage routes. The revision plan accepts `?limit=`
(default 20, maximum 100).

Changed responses: `GET /flashcards` and the single-card routes now include
`syllabus_status` and `current_topic_id`; `GET /study-planner/goals` and the goal routes
include `topic_targets` and `superseded_targets`; `POST /study-planner/goals/{id}/replan`
accepts an optional `retarget` boolean, defaulting to false.

```powershell
$Api = "http://127.0.0.1:8000/api/v1"
$Headers = @{ Authorization = "Bearer $AccessToken" }
Invoke-RestMethod -Headers $Headers -Uri "$Api/courses/$CourseId/student-progress" |
  Select-Object -ExpandProperty mastery
Invoke-RestMethod -Headers $Headers -Uri "$Api/courses/$CourseId/revision-plan?limit=5" |
  Select-Object -ExpandProperty recommendations |
  Format-Table title, mastery_level, priority, @{ n = "why"; e = { $_.reasons -join "; " } }
Invoke-RestMethod -Headers $Headers -Uri "$Api/courses/$CourseId/syllabus/continuity"
```

## 4. Frontend

The **My Progress** tab now opens with teaching coverage and the student's own mastery
side by side, under a line saying they measure different things, followed by a server
ranked **Revise next** list where each entry shows its reasons and buttons for the
suggested actions. A notice appears when the student has work on topics a newer syllabus
version replaced or removed. **Not taught yet** collapses the topics still waiting for a
lecture.

The **Study Planner** names each changed target ("Normalisation is now Normalization")
and offers a tick box on replanning to follow those topics into the current version.
Flashcards whose topic was renewed or retired say so on the card.

Files: `app/lib/api/student-progress.ts` (new), `app/lib/api/study-planner.ts`,
`app/lib/api/flashcards.ts`, `app/components/workspace/learning-progress.tsx`,
`study-planner.tsx`, `flashcard-workspace.tsx`.

## 5. Database migration

One additive revision, `b7e41c9a5d02`, creating `syllabus_topic_links` and its indexes.
It creates no column on an existing table, reads no existing row and deletes nothing.
Downgrade drops only that table, whose contents confirming a version can rebuild.

Review the SQL before applying it to any other database:

```powershell
python -m alembic heads
python -m alembic upgrade 3c81358a47e2:head --sql | Out-File -Encoding utf8 .\student-upgrade.sql
```

```powershell
python -m alembic upgrade head
```

**Applied to the local `academic_ai` database on 11 November 2026**, taking it from
`3c81358a47e2` to `b7e41c9a5d02`. Row counts before and after were identical for every
existing table (17 users, 8 courses, 8 syllabus topics, 2 syllabus documents, 11 syllabus
mappings, 10 lectures, 1 practice exam), and the new table was created with its four
indexes, both check constraints and the unique pair constraint.

Until the migration is applied elsewhere, the three new endpoints and the version-aware
fields will fail on a query against the missing table. Confirming a syllabus version keeps
working: link building is wrapped in a savepoint and logs the failure.

## 6. Tests

Added: `tests/test_student_progress.py` (mastery thresholds, coverage never implying
mastery, superseded work following its successor, revision ordering, deadline urgency,
reasons stating only observed facts, planner priorities) and
`tests/test_syllabus_continuity.py` (title and embedding linking, the similarity floor,
ambiguous titles, no previous version, transitive chains, cycles, the continuity report).
Extended: `tests/test_flashcards.py` (deck includes earlier versions of a topic),
`tests/test_study_planner.py` (retargeting and completed-minute credit, target standing),
`tests/test_material_permissions.py` (course access on the three routes, and a 100%
covered course reporting zero mastered topics).

`tests/test_student_progress_postgres.py` is an opt-in workflow against a migrated
disposable PostgreSQL database. It confirms version one, records a flashcard, a recorded
recall and a wrong practice answer against one of its topics, confirms a version two that
renames that topic, and then asserts that the link was made by embedding while the
unchanged title linked by name, that re-linking adds nothing, that version one keeps its
own topic rows, that the deck finds the card through the new topic, that the practice
carries over as `developing` with `includes_superseded_work`, that an untouched topic
stays `unassessed` while no lecture coverage is claimed, and that the continuity report
names the move. It runs inside one rolled-back transaction with stubbed embeddings, so it
calls no provider and leaves no rows behind.

```powershell
python -m pytest -q
$env:AUDAXITY_DATABASE_INTEGRATION = "1"
python -m pytest -q tests/test_student_progress_postgres.py tests/test_syllabus_postgres.py
```

The run on 11 November 2026 reported **89 passed and six skipped** by default, and **92
passed and three skipped** with `AUDAXITY_DATABASE_INTEGRATION=1` against the migrated
local database. The three remaining skips are the opt-in Tesseract OCR and Docling
download suites. The frontend type check and production build passed.

## 7. Limits

- Links are built from the previously active version to the new one. A course that
  confirms versions while an older one is active still resolves transitively, but a
  version confirmed before this feature existed has no links until its course confirms
  another version. `link_versions` can be called for any pair if a backfill is wanted.
- Linking costs one nearest-neighbour query per previous topic whose title did not match.
  For the 2,000-topic ceiling that is bounded but not instant; it runs inside the confirm
  request.
- Mastery counts practice exams and flashcards. Study-companion conversations and read
  notes are not evidence of understanding and are deliberately excluded.
- PYQ frequency counts the papers this student uploaded, so it reflects their own library
  rather than a shared question bank.
- Revision urgency uses the nearest study goal in UTC dates. A student with no goal gets
  an unweighted ranking.
- Practice exams, generated flashcards and paper matching still require topics from the
  active version, so a superseded topic cannot be the source of new work. Earlier work on
  it stays readable and keeps counting through its successor.
