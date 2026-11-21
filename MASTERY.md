# Student Mastery Intelligence

Per-student, per-topic understanding, built on the syllabus layer described in
[SYLLABUS.md](SYLLABUS.md) and the student layer in
[STUDENT_INTELLIGENCE.md](STUDENT_INTELLIGENCE.md). Mastery here is never derived from
lecture coverage: a professor teaching a topic is not proof a student understood it, and
one correct answer is not proof of lasting understanding.

## 1. Architecture audit

Verified against the code and against the live `academic_ai` database on 11 November 2026,
not against planning documents.

### 1.1 How a practice question refers to a topic today

`app/models/practice_exam.py` stores an exam as two JSONB columns and nothing else:

```
practice_exams(id, user_id, course_id, difficulty, duration_minutes, questions, result, created_at)
```

* `questions` is a JSON array. Each element carries `topic_id` (a UUID string),
  `prompt`, four `options`, `correct_index`, `explanation` and `lecture_ids`.
* `result` is written once on submission and holds `feedback`, a parallel array whose
  entry *i* belongs to question *i* — `grade()` in `app/services/practice_exam_service.py`
  zips the two with `strict=True`.
* Difficulty lives on the **exam**, not on the question. There is no per-question
  difficulty anywhere in the schema.
* There is **no join table**: confirmed by inspecting `app/models/` and the live schema.
  Every consumer (`student_progress_service.topic_signals`,
  `flashcard_service.priority_topics`, `syllabus_continuity_service.student_topic_usage`)
  reaches into the JSONB and parses the string by hand.
* A question has **no identity of its own** — no `question_id` column or key. The only
  stable handle is its position in the array, which is exactly the handle grading already
  relies on. Questions are written once by `create()` and never mutated; `submit()` writes
  only `result`. So `(exam_id, question_index)` is a stable identity and is used as such
  below.

Live data on the local database: one practice exam, five questions, all five carrying a
`topic_id`. That topic (`a1a1f385...`, "binary search") exists but has
`syllabus_document_id IS NULL` — it is a legacy manual topic, while the course it belongs
to (`9527c089...`, "dsa") has a confirmed 62-topic version. So every stored question in the
real database is the legacy case: usable in the quiz, not attributable to a topic of the
active syllabus version.

### 1.2 Is a real question to topic relationship the smallest safe extension?

Yes, provided it is an **additive table beside the JSONB, not a rewrite of it**.

Rewriting `practice_exams.questions` into normalised rows would rewrite stored student
work, break the positional contract `grade()` depends on, and force a data migration over
exam history for no behavioural gain — which is the reasoning
`STUDENT_INTELLIGENCE.md` recorded for leaving it alone, and it still holds.

But the JSONB `topic_id` cannot be the authority for mastery either:

* it is whatever the generator put there, with no record of where it came from;
* it cannot be corrected without editing stored student work;
* it cannot express "a model guessed this" versus "the teacher said so";
* it cannot express "this question maps to no topic in this version" as a first-class
  fact, only as a lookup that happens to fail.

So the mapping gets its own table, keyed by `(source_kind, source_id, question_index)`,
carrying provenance, confidence and an approval state. The JSONB stays exactly as it is
and remains what the quiz reads. Nothing about taking or grading a quiz changes.

### 1.3 Mastery today

`app/services/student_progress_service.py` computes mastery on every request, from
scratch, and persists nothing:

* `topic_signals()` scans every exam, flashcard, flashcard review and uploaded paper for
  the student and buckets them per topic through `TopicContinuity`.
* `mastery_level()` is `(correct + recalls) / (answered + reviews)` with a 3-attempt floor
  and two thresholds, returning `mastered` / `developing` / `struggling` / `unassessed`.
* Nothing weighs difficulty, nothing decays with time, nothing counts *distinct* questions,
  and there is no confidence number — "0.8 from four answers" and "0.8 from forty" report
  identically.

This pass deepens that model and persists it. It extends the service rather than
competing with it: `mastery_level()`, `topic_signals()`, `revision_plan()` and
`revision_topic_priorities()` keep their names, signatures and behaviour, so
`GET /courses/{id}/student-progress`, `GET /courses/{id}/revision-plan` and the study
planner are unchanged.

### 1.4 What is reused, not rebuilt

| Need | Reused from |
| --- | --- |
| Version carry-over of student work | `syllabus_topic_links` + `TopicContinuity.resolve()/equivalents()` in `syllabus_continuity_service.py`. No second mapping mechanism is introduced |
| Teaching coverage | `syllabus_coverage_service.course_progress()`, read-only, reported beside mastery and never merged into it |
| Version selection | `checked_version()` and `active_version()` |
| Course permissions | `CourseService.get_course_for_user` (student or owning teacher) and `get_course` (owning teacher only) |
| Spaced repetition | `flashcard_service.sm2()` — see 1.5 |
| Quiz generation and grading | `practice_exam_service` — untouched apart from recording mappings and triggering a recompute after an existing commit |

### 1.5 Retention: SM-2 or FSRS

FSRS fits seventeen parameters to a review log of graded recalls per user. This repository
has no such log for quiz answers — a practice answer is binary correct/incorrect, there is
no four-button grade, and there are five questions of history in the live database. Fitting
FSRS here would mean shipping the authors' default parameters under a name that implies
they were fitted, which claims more than the data supports.

SM-2 is already implemented in `flashcard_service.sm2()`, already tested, already the
scheduler students see on flashcards, and its inputs (ease, repetitions, interval) are
derivable from a replay of attempts. Decision: **reuse `sm2()` unchanged**, mapping a
binary answer plus the exam's difficulty onto an SM-2 rating, and keep the function in one
place. Nothing new is invented.

## 2. Design

### 2.1 Question to topic mapping with provenance

New table `question_topic_mappings`, one row per mapped question:

```
(id, course_id, source_kind, source_id, question_index, topic_id,
 provenance, confidence, status, decided_by, decided_at, created_at, updated_at)
unique (source_kind, source_id, question_index)
```

* `source_kind` is `practice_exam` today; the key shape admits `question_paper` later.
* `provenance` is one of `quiz_metadata`, `teacher_assigned`, `ai_generated`,
  `teacher_approved`.
* `status` is `authoritative`, `provisional` or `rejected`. **Only `authoritative` rows
  feed mastery.**
* `quiz_metadata` — the `topic_id` the generator wrote, accepted only when the topic row
  exists and belongs to the same course. Authoritative at confidence 1.0, because the
  question was generated *from* that topic under a prompt that may only use the supplied
  IDs, and `create()` rejects any other ID.
* `ai_generated` — a mapping inferred for a question that has none. Always written as
  `provisional`, whatever its confidence. It never becomes authoritative on its own; a
  teacher approving it rewrites the row as `teacher_approved`. Low-confidence AI mappings
  therefore cannot silently become authoritative, and neither can high-confidence ones.
* `teacher_assigned` / `teacher_approved` — authoritative at 1.0, recording who decided.
* A question with no row, or only a provisional or rejected row, is **unmapped**: it stays
  in the quiz, is still graded, still appears in results, and is simply absent from topic
  mastery. Unmapped counts are reported so the exclusion is visible rather than silent.

Mappings are synced idempotently when an exam is created, when it is submitted, and by a
backfill helper for existing exams. A sync never overwrites a teacher's decision.

### 2.2 Mastery model

New table `topic_mastery`, one row per `(user, course, syllabus_document_id, topic)` —
`syllabus_document_id` is NULL for the legacy scope, with two partial unique indexes so
both scopes stay unique.

The row is a **materialisation, not a source of truth**. It is recomputed by replaying the
authoritative attempt records in chronological order; it stores no student answer. Deleting
every row and recomputing reproduces the same numbers, which is also what makes the update
engine idempotent by construction.

Per attempt *i*, in order of `(submitted_at, exam_id, question_index)`:

* difficulty weight `w` from the exam's difficulty — easy 0.7, medium 1.0, hard 1.3.
  A hard question answered correctly lifts more than an easy one; an easy one answered
  wrongly costs more.
* recency weight `r = max(floor, 0.5 ** (age_days / half_life))`, half-life 30 days,
  floor 0.25, so old evidence fades but never disappears.

```
estimated_mastery = sum(r*w*correct) / sum(r*w)
confidence        = min(1, distinct_questions / 5)
```

Confidence counts **distinct questions**, not attempts, so answering the same question five
times does not look like five pieces of evidence.

Categories, all thresholds configurable:

| Category | Condition |
| --- | --- |
| `not_assessed` | no authoritative attempt |
| `insufficient_evidence` | fewer than 2 distinct questions |
| `learning` | mastery < 0.50 |
| `developing` | mastery < 0.70 |
| `proficient` | mastery < 0.85, or at least 0.85 with confidence below 0.6 |
| `strong` | mastery at least 0.85 and confidence at least 0.6 |

One easy question answered correctly is therefore `insufficient_evidence`, never
`proficient`. A topic nobody has been asked about is `not_assessed`, which is reported
apart from every weak category.

An `evidence` JSON blob on the row carries the components the category was derived from —
attempts, distinct questions, correct and incorrect counts, per-difficulty breakdown,
weighted totals, first and last attempt — so every number on screen can be explained from
stored facts.

### 2.3 Three separate retention concepts

| Concept | Column | Behaviour |
| --- | --- | --- |
| Historical demonstrated mastery | `demonstrated_mastery`, `demonstrated_at` | The highest mastery ever reached, with the date. Monotonic. Time never lowers it |
| Current estimated retention | computed at read time from `stability` and `last_attempt_at` | `exp(-elapsed / stability)`. Decays |
| Next review | `next_review_at` | `last_attempt_at + interval_days` from `sm2()` |

The decaying number is derived at read time and is never written back over the historical
one.


## 3. What was built

| File | Purpose |
| --- | --- |
| `app/models/question_topic_mapping.py` | The question-to-topic relationship, with provenance, confidence and an approval state |
| `app/models/topic_mastery.py` | The per-student, per-version, per-topic materialisation |
| `app/services/question_mapping_service.py` | Recording mappings, reading attempts from them, and the teacher's decisions |
| `app/services/topic_mastery_service.py` | The explainable model, the replay engine and the retention arithmetic |
| `app/services/mastery_report_service.py` | Student overview, topic detail, revision queue, recommendations, teacher aggregates |
| `app/schemas/topic_mastery.py` | Response shapes, with teaching and mastery as separate objects throughout |
| `app/api/v1/mastery.py`, `app/api/v1/router.py` | The new routes |
| `app/services/practice_exam_service.py` | Records mappings on create and submit, and refreshes mastery after the submission is committed |
| `app/core/config.py` | Nine mastery settings, all thresholds |
| `alembic/versions/c5f2a9d14b76_add_student_mastery.py` | One additive revision creating the two tables |

| Frontend file | Purpose |
| --- | --- |
| `app/lib/api/mastery.ts` | Typed client for the new routes |
| `app/components/workspace/mastery-workspace.tsx` | The student's dashboard: overview, units, topic detail, revision queue |
| `app/components/workspace/mastery-insights.tsx` | The teacher's class view and question attribution review |
| `app/components/workspace/course-workspace.tsx` | A **My Understanding** tab for students and a **Class understanding** tab for teachers |

Nothing in `student_progress_service.py`, `syllabus_continuity_service.py`,
`syllabus_coverage_service.py` or the quiz generator was rewritten. The existing
`student-progress`, `revision-plan` and `continuity` responses are what they were.

## 4. The update engine

`POST /practice-exams/{id}/submit` is unchanged in what it returns and in what it stores.
After it has committed the student's answers it does two further things, each in its own
transaction and each unable to fail the submission:

1. `record_exam_topics` writes the question-to-topic mappings, inserting on conflict so a
   repeat writes nothing and a teacher's decision is never overwritten.
2. `refresh_after_submission` recomputes the student's mastery for the active version and
   for the legacy scope.

Recomputing is not incremental. `recompute_course_mastery` reads every authoritative
attempt, groups it by the topic the chosen version resolves it to, replays each group in
chronological order and replaces the row. Processing the same attempt twice is therefore
not a special case to defend against — it is the normal path, and it produces the same
numbers. The opt-in PostgreSQL test runs it four times over one exam and asserts that
every stored figure, the SM-2 interval included, is identical and that exactly one row
exists.

If the refresh fails, the answers are already saved, the failure is logged, and the next
read or submission rebuilds the row from the same attempts.

## 5. API

All paths are under `/api/v1`, use the existing Bearer token, and accept
`?version_id=<uuid>` or `?legacy=true` like the other version-aware routes.

| Method and path | Who | Purpose |
| --- | --- | --- |
| `GET /courses/{id}/mastery` | Student or owning teacher | Per unit and topic: category, estimate, confidence, evidence counts, demonstrated mastery, estimated retention, next review — beside teaching coverage |
| `GET /courses/{id}/mastery/topics/{topic_id}` | Student or owning teacher | One topic, with the graded answers the estimate came from and how each was attributed |
| `GET /courses/{id}/mastery/revision-queue` | Student or owning teacher | Three lists: due for review, weak evidence, taught but not assessed. `?limit=` up to 100 |
| `GET /courses/{id}/mastery/insights` | Owning teacher only | Per-topic class aggregates with sample sizes |
| `GET /courses/{id}/question-mappings` | Owning teacher only | Every question of the course's practice sets and the topic it is attributed to |
| `POST /courses/{id}/question-mappings/{source_id}/{index}` | Owning teacher only | Assign, approve or reject an attribution |
| `POST /courses/{id}/question-mappings/backfill` | Owning teacher only | Record mappings for exams generated before the table existed |

No route here takes a student identifier. Every student-facing query is built from the
token holder's own id, so there is no URL to edit to read another student's history; a
test asserts that no path in the router contains a student or user segment. The teacher
routes go through `CourseService.get_course`, which admits only the teacher who owns the
course, and they return counts, never a student's record.

```powershell
$Api = "http://127.0.0.1:8000/api/v1"
$Headers = @{ Authorization = "Bearer $AccessToken" }
Invoke-RestMethod -Headers $Headers -Uri "$Api/courses/$CourseId/mastery" |
  Select-Object -ExpandProperty mastery
Invoke-RestMethod -Headers $Headers -Uri "$Api/courses/$CourseId/mastery/revision-queue?limit=5" |
  Select-Object -ExpandProperty due_now |
  Format-Table title, category, @{ n = "why"; e = { $_.reasons -join " " } }
```

## 6. Configuration

| Setting | Default | Meaning |
| --- | --- | --- |
| `MASTERY_RECENCY_HALF_LIFE_DAYS` | 30 | How fast an answer's weight halves |
| `MASTERY_RECENCY_FLOOR` | 0.25 | The weight old evidence never falls below |
| `MASTERY_CONFIDENCE_QUESTIONS` | 5 | Distinct questions for full confidence |
| `MASTERY_MIN_DISTINCT_QUESTIONS` | 2 | Below this, `insufficient_evidence` whatever the score |
| `MASTERY_LEARNING_BELOW` | 0.50 | Below this, `learning` |
| `MASTERY_DEVELOPING_BELOW` | 0.70 | Below this, `developing` |
| `MASTERY_STRONG_AT` | 0.85 | At or above this, `strong` if confidence allows |
| `MASTERY_STRONG_CONFIDENCE` | 0.60 | A high score below this confidence reports as proficient, not strong |
| `MASTERY_REVIEW_RETENTION` | 0.70 | Retention below this asks for a review |

Difficulty weights (easy 0.7, medium 1.0, hard 1.3) live in
`question_mapping_service.DIFFICULTY_WEIGHTS`. The teacher aggregate floor is
`mastery_report_service.MIN_COHORT`, three assessed students.

## 7. What the rules mean in the code

| Rule | Where it is enforced |
| --- | --- |
| Coverage never raises mastery | Coverage is read for display only. `evaluate()` takes attempts and a clock, and nothing else; a 100%-taught course with no answers reports every topic `not_assessed`, which a test asserts |
| Unassessed is not weak | `not_assessed` is its own category, listed in its own section of the revision queue, and `priority_of` ranks it below every category with demonstrated weakness |
| A single easy question is not proficiency | `category_for` returns `insufficient_evidence` below `MASTERY_MIN_DISTINCT_QUESTIONS` distinct questions, and `demonstrated_mastery` is not recorded at all below that threshold |
| Low-confidence AI mappings do not become authoritative | `suggest_mapping` always writes `provisional`, and a database check constraint refuses an `ai_generated` row in the `authoritative` state, so no future code path can promote one |
| Legacy questions stay usable | A question with no mapping is untouched by all of this: it is generated, served, answered and graded exactly as before, and only its contribution to topic mastery is absent. The count of such answers is reported to the student and to the teacher |
| Idempotent updates | The engine replaces rather than increments, and mapping inserts are `ON CONFLICT DO NOTHING` |
| History preserved | No student answer is read for anything but counting, and none is written. `demonstrated_mastery` is monotonic within a replay and retention is derived at read time |
| Version changes are safe | Attribution goes through `TopicContinuity.resolve()` on `syllabus_topic_links`. A topic with no successor in the chosen version contributes to nothing and is counted as an unattributed attempt rather than landing on a neighbour |
| One student cannot read another's | No student identifier in any path or query; every query is built from the token holder's id |

## 8. Database migration

One additive revision, `c5f2a9d14b76`, creating `question_topic_mappings` and
`topic_mastery` with their indexes and constraints. It creates no column on an existing
table, reads no existing row, and deletes nothing, so every existing row count is
unchanged by it.

Review the SQL before applying it anywhere:

```powershell
python -m alembic heads
python -m alembic upgrade b7e41c9a5d02:head --sql | Out-File -Encoding utf8 .\mastery-upgrade.sql
```

```powershell
python -m alembic upgrade head
```

**Applied to the local `academic_ai` database on 11 November 2026**, taking it from
`b7e41c9a5d02` to `c5f2a9d14b76`. Row counts before and after were identical for every
one of the twenty existing tables (17 users, 8 courses, 10 lectures, 10 notes, 10
transcripts, 70 syllabus topics, 7 units, 2 syllabus documents, 259 syllabus mappings,
22 RAG chunks, 6 enrolments, 2 conversation threads, 4 messages, 1 practice exam, and
the empty flashcard, paper, plan and topic-link tables). Both new tables were created
empty, `question_topic_mappings` with its five indexes, its unique question key and its
five check constraints, and `topic_mastery` with its six indexes, its four check
constraints and the two partial unique indexes that keep the versioned and legacy scopes
separate.

The database refuses the dangerous row directly. Inserting an `ai_generated` mapping in
the `authoritative` state against the live schema raises
`CheckViolation: ck_question_topic_mappings_ai_not_authoritative`, while the same row as
`provisional` is accepted. A model's guess cannot count towards anyone's mastery without
a teacher approving it, whatever any future code path tries.

Existing practice exams are not backfilled by the migration. A teacher can record
mappings for them with `POST /courses/{id}/question-mappings/backfill`, or from the
**Attribute older questions** button in the class view. Until then those questions stay
fully usable in quizzes and are reported as unattributed.

Downgrade drops only the two new tables. `topic_mastery` is a materialisation, so
dropping it loses nothing a recompute cannot rebuild; `question_topic_mappings` loses
teacher decisions, which would have to be made again.

Until the migration is applied, the new routes fail on a query against the missing
tables. Generating and submitting a practice exam keeps working: both new steps are
wrapped and logged, and a failure leaves the student's answers exactly as saved.

## 9. Tests

Added:

* `tests/test_question_mapping.py` — the generator's own topic recorded as authoritative
  quiz metadata; a topic from another course, a missing topic and a malformed one all
  left unmapped; the insert's own conflict clause; only authoritative mappings becoming
  attempts; unmapped answers reported rather than hidden; an AI mapping provisional at
  0.99 confidence; a teacher approving it, reassigning it, and rejecting it; a rejected
  question still carrying its question text in the exam.
* `tests/test_topic_mastery.py` — nothing claimed with no evidence; one correct easy
  question reading as `insufficient_evidence` with no demonstrated mastery recorded;
  thresholds driving every category and being configurable; confidence counting distinct
  questions rather than repeats; difficulty changing what an answer is worth; recent
  evidence outweighing old without erasing it; determinism; the explanation stating only
  counted facts; a decaying retention estimate leaving `demonstrated_mastery` untouched;
  the SM-2 rating mapping and lapse behaviour; a fully taught course reporting no
  mastery; unassessed never outranking demonstrated weakness; and reasons that separate
  "not taught" from "not understood".
* `tests/test_topic_mastery_postgres.py` — opt-in, against a migrated disposable
  database: four recomputes producing identical rows and exactly one row per topic; a
  legacy question answered but attributed to nothing; the student's saved answers
  unchanged; another enrolled student seeing none of it; a renamed topic in a new version
  carrying the work to its successor and to no other topic while version one keeps its
  own row; and the teacher aggregate withholding a one-student average while naming the
  sample size.

Extended: `tests/test_material_permissions.py` — a student reading only their own
mastery, the absence of any student identifier in the router's paths, an unenrolled
student refused on all three student routes, and a student refused the class view, the
mapping report, a mapping decision and the backfill.

```powershell
python -m pytest -q
$env:AUDAXITY_DATABASE_INTEGRATION = "1"
python -m pytest -q tests/test_topic_mastery_postgres.py
```

The run on 11 November 2026 reported **160 passed and eight skipped** by default, and
**164 passed and four skipped** with `AUDAXITY_DATABASE_INTEGRATION=1` against the
migrated local database, the new PostgreSQL workflow among them. The four remaining
skips are the opt-in Tesseract OCR and Docling download suites. The frontend type check
and production build passed.

## 10. Limits

* Mastery counts answered practice-exam questions only. Flashcard recalls feed the
  existing `student-progress` mastery but not this model: a recall is a cue-and-answer
  under the student's own grading, and mixing it with a graded multiple-choice answer
  would blur what the number means. The flashcard scheduler is unchanged and its cards
  still appear as recommended actions.
* Difficulty is the exam's, because the schema has no per-question difficulty. Every
  question in a `hard` set is weighted as hard.
* The AI mapping path exists and is provisional-only; no model is called to produce
  suggestions yet. `suggest_mapping` is the entry point when one is.
* The teacher aggregate reads the stored rows, which are refreshed when a student submits
  or opens their dashboard. A student who has not done either since their last submission
  is counted from their last computed state.
* Retention uses the SM-2 interval as the decay constant, so it is as good as SM-2's
  interval. It is an estimate of what survives, labelled as one, and it never overwrites
  what was demonstrated.
* `MIN_COHORT` is three assessed students. A course with two students gets no per-topic
  aggregate at all, which is the intended trade.
