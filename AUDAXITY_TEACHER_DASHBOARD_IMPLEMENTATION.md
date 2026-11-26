# Audaxity: Teacher Dashboard and Syllabus-Driven Teaching Platform

**Implemented:** 23–24 November 2026
**Repositories:** `academic-ai-backend`, `academic-ai-frontend`
**Starting point:** backend `bd690f1`, frontend `f0c3366`

This records what already existed and was reused, what was added, every file touched,
and what was actually run. It also states plainly what is not finished.

---

## 0. A correction to the earlier audit

The audit in `audit-reports/` was produced against a **stale frontend checkout**
(`da9b8c4`, 5 commits). The frontend had in fact moved on to `f0c3366` (9 commits),
and four of those commits added a large amount of UI. Several things that audit
called "BACKEND ONLY" already had a working interface:

| Audit said | Actually already built |
|---|---|
| Syllabus upload/parse/review: no UI | `app/components/workspace/syllabus.tsx` (801 lines) — upload, parse, editable preview, confirm, versions, coverage |
| Student dashboard: no UI | `app/routes/dashboard.tsx` + `student-shell.tsx` |
| Flashcards, practice, past papers, planner, mastery, progress: no UI | All present as workspace components |
| Institution delivery oversight: no UI | `app/routes/institution-delivery.tsx` |
| Client timeout fixed at 30 s | `apiClient.request` already takes a per-call timeout; syllabus parse/confirm use 300 s |

The audit's **core findings still stand**: lecture processing is synchronous and will
time out on a full-length lecture, in-browser recording is held in memory and can be
lost, the API base URL is hard-coded to `127.0.0.1:8000`, and there is no durable job
queue. None of those were in this task's scope and none were fixed here.

**The gap this work actually filled:** there was no teacher home at all. `/workspace`
is the *student* dashboard, and a teacher landing there was told "It is the student
view… Your teaching is under Delivery." There was no course-creation form beyond name
/ code / description, no teaching plan, no class-level workspace, and no teaching
material generation.

---

## 1. What already existed and was reused

Nothing in this list was rebuilt, replaced or forked.

| Reused | Where | How it is used now |
|---|---|---|
| JWT auth, `get_current_user` | `app/database/dependencies/auth.py` | Every new endpoint |
| Course ownership checks | `CourseService.get_course` | The only authorisation rule in the new API |
| Syllabus parsing (Docling/PyMuPDF + LLM structurer) | `app/ai/syllabus/parser.py`, `structurer.py` | Unchanged except that it now also extracts teaching hours |
| Syllabus upload → parse → preview → confirm | `SyllabusDocumentService`, `/api/v1/syllabus/*` | Unchanged; the planner reads the confirmed version |
| Syllabus alignment engine (embeddings + LLM verification + verbatim evidence) | `app/ai/syllabus/alignment.py` | Unchanged; it is the sole source of "what was actually taught" |
| Coverage normalisation | `syllabus_coverage_service.normalized_mapping` | Reused by the new class-level comparison so verdicts match everywhere |
| Lecture pipeline (Whisper → chunk → notes → PDF/HTML) | `app/ai/pipeline/lecture_pipeline.py` | Unchanged; only gained an optional `planned_class_id` |
| LLM client with provider fallback, retry, backoff, call recording | `app/ai/llm/llm_client.py` | Used by the planner and every material generator |
| `record_calls()` | `llm_client` | Captures which provider/model actually produced each material |
| Recording + upload UI | `record-audio.tsx`, `LectureSubmission` | Same components, now optionally linked to a planned class |
| Syllabus UI | `syllabus.tsx` | Mounted as-is on the new course workspace's Syllabus tab |
| App shell CSS and layout | `student.css` (`student-app`, `student-section`, …) | The teacher shell renders the same classes, so there is no styling fork |
| `useResource`, `ErrorNotice`, `StatusNotice`, `Empty`, `Skeleton` | existing hooks/components | Used throughout the new screens |
| Alembic chain | single head `l8ef0db51279` | One new revision on top; head is now `m9f0a1b62384` |

---

## 2. What was added

### Phase 1 — Course and dashboard
- Course delivery settings: semester/academic year, department, start and end dates,
  classes per week, minutes per class. All nullable, so every existing course is
  untouched and still works.
- `GET /teaching/overview`: the teacher's home. Per course: students, lectures, notes
  awaiting review, syllabus state, plan state, classes held vs planned, weighted
  syllabus coverage, next class, classes behind schedule, and a single **next step**
  ("Upload the official syllabus", "Generate a teaching plan", "Review 2 lecture
  notes"…).
- A teacher application at `/teach` with its own shell and navigation.

### Phase 2 — Syllabus intelligence
- `official_hours` extracted from the syllabus document onto units and topics, and
  persisted on confirmation. The structurer prompt now asks for hours **only when the
  source states them**, and never to guess.
- The existing syllabus workspace is mounted on the course's Syllabus tab, so a
  teacher reaches upload → parse → edit → confirm from inside the course.

### Phase 3 — Class estimation and teaching planner
The engine is in four separable parts, and only one is a model's opinion:

1. **Budget (arithmetic).** Minutes per topic. Official hours are used where printed;
   a unit's hours are shared across its topics by weight so a 9-hour unit does not
   give each topic 9 hours. Otherwise 20 min/topic + 8 min/subtopic, **labelled as an
   estimate**.
2. **Capacity (arithmetic).** How many sessions the term actually allows, from the
   dates, the weekly cadence and the holidays the teacher listed.
3. **Allocation (model, with a deterministic fallback).** Grouping, order, titles,
   objectives, teaching notes, and where revision/assessment belong. Topics are
   passed as **integer indexes, never UUIDs**, so a corrupted identifier is an obvious
   validation failure rather than a plausible-looking wrong answer. A plan that drops
   a topic or cites one that does not exist is refused.
4. **Scheduling (arithmetic).** Real dates on a fixed weekly pattern, skipping
   holidays, stopping at the end of term rather than inventing dates past it.

Teachers can review, retitle, re-date, change duration and kind, add and delete
classes, move topics between classes, replace a class's topics, mark a class held or
cancelled, add holidays and re-date the remaining classes, and approve. **An
AI-proposed plan is always a draft**; only one plan per course can be approved, which
the database enforces with a partial unique index.

### Phase 4 — Class workspace and material generation
Each planned class has a workspace showing its topics and subtopics, objectives,
duration, teaching guidance, the previous class and the next class's topics, its
recordings, and material generation for seven kinds: **teaching notes, presentation
(.pptx), worked examples, practice questions, classroom activities, opening recap,
assignment**.

Every generator is grounded in the same block: the course, the unit, **the exact
syllabus topics allocated to that class** (plus their subtopics), the class's
objectives, its length and the academic level. Every output is validated against a
strict schema before being stored.

**PPT generation** produces a real downloadable `.pptx` via `python-pptx`: 16:9,
Audaxity navy on white, 34 pt headings and 17–22 pt bullets (readable from the back
of a room), at most six bullets per slide, a title slide, an objectives slide, content
slides, at least one worked-example slide, at least one check-understanding slide, a
summary slide, and **speaker notes on every slide** so the detail is where the teacher
can see it and the class cannot.

### Phase 5 — Existing recording, connected
- `Lecture.planned_class_id` (nullable, `ON DELETE SET NULL`). A lecture recorded
  outside any plan is still valid, and deleting a plan never deletes teaching.
- The existing upload and transcript endpoints take an optional `planned_class_id`;
  recording from a class workspace links automatically. An existing lecture can be
  linked or unlinked afterwards.
- `GET /teaching/classes/{id}/delivery` compares planned against taught using the
  existing alignment output, and reports three separate readings: **taught as
  planned**, **missed** (planned, no evidence), **taught additionally** (evidenced but
  not planned for this class). Evidence excerpts and timestamps are shown. A topic
  only *mentioned* is not credited as taught. A subtopic's evidence counts towards the
  parent topic that was actually scheduled.

### Phase 8 — Teaching progress
`GET /teaching/courses/{id}/progress` reports schedule progress and syllabus coverage
as **two separate keys with their own wording**, plus a note saying they are different
readings and will not match. Holding a class is not evidence that its topics were
taught; a class marked held but never recorded contributes nothing to coverage, by
design.

---

## 3. Files changed

### Backend — new (12)
```
alembic/versions/m9f0a1b62384_add_teaching_planner.py
app/models/teaching_plan.py
app/ai/planner/__init__.py
app/ai/planner/prompts.py
app/ai/planner/estimation.py
app/ai/materials/__init__.py
app/ai/materials/prompts.py
app/ai/materials/generation.py
app/ai/materials/ppt_builder.py
app/schemas/teaching_plan.py
app/schemas/class_material.py
app/api/v1/teaching.py
app/services/teaching_plan_service.py
app/services/teaching_dashboard_service.py
app/services/class_material_service.py
app/services/class_coverage_service.py
tests/test_teaching_planner.py
```

### Backend — modified (15)
| File | Change |
|---|---|
| `app/models/course.py` | 6 nullable delivery columns, `teaching_plans` relationship |
| `app/models/lecture.py` | nullable `planned_class_id` + relationship |
| `app/models/syllabus.py`, `syllabus_unit.py` | nullable `official_hours` |
| `app/models/__init__.py` | registers the 4 new models |
| `app/schemas/course.py` | `CourseDelivery` with bounds and a term-date validator |
| `app/schemas/syllabus_document.py` | optional `hours` on every academic node |
| `app/services/course_service.py` | persists delivery settings; `validate_delivery` re-checks dates against the merged row |
| `app/services/syllabus_document_service.py` | persists `official_hours` on confirm |
| `app/services/lecture_service.py` | optional `planned_class_id` |
| `app/ai/syllabus/structurer.py` | prompt asks for stated hours only, never guessed |
| `app/api/v1/lectures/router.py` | optional `planned_class_id` on both submission paths, validated to belong to the course |
| `app/api/v1/router.py` | registers the teaching router |
| `pyproject.toml`, `uv.lock` | added `python-pptx>=1.0.2` |

### Frontend — new (9)
```
app/lib/api/teaching.ts
app/components/workspace/teacher-shell.tsx
app/components/workspace/teaching-plan.tsx
app/components/workspace/class-materials.tsx
app/routes/teach.tsx
app/routes/teach-courses.tsx
app/routes/teach-course.tsx
app/routes/teach-class.tsx
app/teaching.css
```

### Frontend — modified (8)
| File | Change |
|---|---|
| `app/routes.ts` | 4 teaching routes added; no student route changed |
| `app/root.tsx` | imports `teaching.css` |
| `app/lib/types.ts` | `Course` delivery fields, `CourseDelivery` |
| `app/lib/api/academic.ts` | `createCourse` takes delivery fields; new `updateCourse`; optional `plannedClassId` on `upload` and `processTranscript` |
| `app/components/workspace/teacher-tools.tsx` | `LectureSubmission` takes optional `plannedClassId` |
| `app/components/workspace/record-audio.tsx` | `RecordAudio` takes optional `plannedClassId` |
| `app/components/workspace/student-shell.tsx` | teachers get a "My teaching" nav link |
| `app/routes/dashboard.tsx` | the teacher empty state now points at `/teach` |
| `package-lock.json` | npm removed `"peer": true` metadata markers during install; no version changed |

---

## 4. Database migration

One revision, `m9f0a1b62384` (revises `l8ef0db51279`). Head is single.

**Purely additive.** No column dropped, no type changed, no row rewritten, no row
count changed. The generated PostgreSQL DDL was inspected offline
(`alembic upgrade … --sql`) and contains only `CREATE TABLE`, `CREATE INDEX` and
`ALTER TABLE … ADD`.

- New tables: `teaching_plans`, `planned_classes`, `planned_class_topics`,
  `class_materials` (all created empty).
- `courses` += `semester`, `department`, `start_date`, `end_date`,
  `classes_per_week`, `class_duration_minutes`, plus 3 CHECK constraints written to
  pass when the columns are null (which is every existing row).
- `syllabus_units`, `syllabus_topics` += `official_hours`.
- `lectures` += `planned_class_id` → `planned_classes(id) ON DELETE SET NULL`.

CHECK constraints are declared in both the models and the migration from the same
tuples, following this project's own note that a CHECK disagreeing with the ORM is
invisible to metadata-built tests.

**Not yet applied to your development database.** See §8.

---

## 5. APIs added

All under `/api/v1/teaching`, all teacher-only, all resolving back to
`CourseService.get_course` for ownership.

| Method | Path | Purpose |
|---|---|---|
| GET | `/overview` | Teacher dashboard |
| GET | `/courses/{id}/progress` | Schedule vs syllabus coverage |
| GET | `/courses/{id}/plan` | Current plan (approved, else newest draft) |
| GET | `/courses/{id}/plannable-topics` | Topics a class can be allocated |
| POST | `/courses/{id}/plan/propose` | Estimate and propose a **draft** plan |
| POST | `/courses/{id}/plan/approve` | Make a plan official |
| POST | `/courses/{id}/plan/reschedule` | Re-date classes not yet held |
| POST | `/courses/{id}/plan/classes` | Insert a class |
| POST | `/courses/{id}/plan/topics/move` | Move a topic between classes |
| GET | `/classes/{id}` | Class workspace payload |
| PATCH | `/classes/{id}` | Edit title/date/duration/kind/status |
| DELETE | `/classes/{id}` | Remove a class |
| PUT | `/classes/{id}/topics` | Replace a class's topics |
| GET | `/classes/{id}/delivery` | Planned vs actually taught |
| GET | `/classes/{id}/materials` | Status of all 7 kinds |
| GET | `/classes/{id}/materials/{kind}` | One material with content |
| POST | `/classes/{id}/materials/{kind}` | Queue generation (**202**) |
| GET | `/materials/{id}/download` | Download the `.pptx` |
| POST | `/lectures/{id}/planned-class` | Link/unlink a lecture |

**Modified:** `POST /lectures/upload` and `POST /lectures/transcript` accept an
optional `planned_class_id`; `POST/PUT /courses/` accept the delivery fields.

Total OpenAPI operations: **165 → 184**.

---

## 6. Tests and builds actually run

| Check | Command | Result |
|---|---|---|
| New test suite | `pytest tests/test_teaching_planner.py` | **31 passed** |
| Full backend suite (SQLite) | `pytest tests` | **452 passed, 1 failed, 9 skipped** (was 416/6/9) |
| Full backend suite (**real PostgreSQL 18.7 + pgvector 0.8.7**) | `pytest tests` with `AUDAXITY_DATABASE_INTEGRATION=1` | **457 passed, 1 failed, 4 skipped** |
| The 1 failure | `test_lecture_voice.py::test_a_language_the_model_cannot_speak_is_refused` | **Pre-existing**, unrelated: needs `soundfile` from the optional `voice` extra, which is not installed |
| The 4 remaining skips | OCR / model-download / test-isolation | Environmental, none database-related: 2 need Tesseract language data, 1 is an opt-in Docling model download, 1 is stubbed by another module in the same run |
| Previously failing | 5 × `test_syllabus_parser.py` | **Now pass** — `uv sync` installed the missing `pymupdf`, `docling`, `python-docx` |
| Previously skipped | 5 opt-in PostgreSQL integration tests | **Now pass** — they had never run before, because no pgvector database existed |
| Migration head | `alembic heads` | single head `m9f0a1b62384` |
| Migration DDL | `alembic upgrade … --sql` | valid, additive-only PostgreSQL |
| Migration **applied** | `alembic upgrade head` against the dev container | 24 revisions applied cleanly, ending at `m9f0a1b62384` |
| Applied schema | `pg_indexes`, `pg_constraint`, `information_schema` | 44 tables; the 4 new tables with 12/13/7/14 columns; all 6 `courses` columns; `official_hours` on units and topics; `lectures.planned_class_id → planned_classes ON DELETE SET NULL`; **the partial unique index kept its `WHERE ((status)::text = 'approved'::text)`**; all 12 CHECK constraints present |
| Test residue | row counts after the suite | all new tables at 0 rows — the integration tests rolled back as designed |
| Backend startup | `TestClient(app)` + OpenAPI | imports clean, 184 operations, all 19 teaching routes registered |
| Frontend typecheck | `npm run typecheck` | **exit 0, no errors** |
| Frontend build | `npm run build` | **built** — 4077 modules, all 4 teaching routes in the bundle |
| PPT renderer | direct render + re-open with `python-pptx` | 16:9, 6 slides, 34/22 pt type, speaker notes present, 44 KB valid `.pptx` |
| Formatting | `prettier --check` | the 9 new frontend files conform |

The new suite covers, against a real SQLite database through the real FastAPI app:
official vs estimated hours, unit-hour sharing by weight, subtopics not being
scheduled separately, holiday skipping, capacity shortfall being reported rather than
hidden, a plan that drops a topic being refused, a plan citing a non-existent topic
being refused, provider failure falling back to a usable plan, draft-until-approved,
only one approved plan per course, re-proposing not disturbing the approved plan, the
full edit surface, cross-course topic rejection, rescheduling leaving held classes
alone, behind-schedule counting, schedule and coverage being reported separately,
`.pptx` generation and authorised download, grounding including subtopics, a failed
generation being retryable, schema rejection of an undrawable slide layout,
planned/missed/extra classification, subtopic evidence crediting its parent, linking a
lecture after the fact, and authorisation (students refused, another teacher refused).

**Two real bugs were found by these tests and fixed:**
1. The partial unique index lost its `WHERE` clause on SQLite, silently degrading to
   "one plan per course". Fixed by declaring `sqlite_where` alongside
   `postgresql_where` in both the model and the migration, so the constraint behaves
   identically on both engines.
2. `add_class` shifted sequence numbers in a single pass; SQLAlchemy batches those
   UPDATEs into one `executemany` whose order it chooses, so the shift collided with
   its own unique constraint. Replaced with the two-phase (negative, then final)
   renumber used elsewhere in the service.

### The development database

`docker-compose.dev.yml` was added because the migrations run
`CREATE EXTENSION vector`, and the team's local PostgreSQL 18 on Windows has no
pgvector — `pg_available_extensions` had no `vector` row, and there is no installer
for it on Windows. The `pgvector/pgvector:pg18` image ships the extension compiled.

It listens on **127.0.0.1:5433**, so it sits alongside the existing server on 5432
rather than replacing it. The original database was never written to: it still holds
its 4 users, 3 courses, 3 lectures and 3 notes, and remains at revision
`742effa7f289`.

Two things that only showed up against a real server, both fixed:
- The PostgreSQL 18 images refuse to start when a volume is mounted at
  `/var/lib/postgresql/data`; 18+ expects the parent `/var/lib/postgresql` so that
  `pg_upgrade --link` can work within one mount point.
- The local database was **22 migrations behind**, not one, so there was never a way
  to apply only the planner migration: it depends on `syllabus_documents` and
  `syllabus_units`, created in between. The whole chain was checked for destructive
  steps first — every pending `upgrade()` is additive, with no `drop_table`,
  `drop_column`, `drop_constraint`, `DELETE`, `TRUNCATE` or bulk `UPDATE`.

### Not run
- **No live model call.** Every test replaces the LLM. No credits were spent and no
  provider was contacted.
- **No live transcription.** Whisper was not run; no real lecture audio exists here.
- **No browser test.** The stack has not been driven through a browser.

---

## 7. What is fully functional

- Teacher dashboard with per-course state and a concrete next step.
- Course creation and editing including the full delivery/timetable settings.
- Syllabus upload → parse → review → confirm, reachable from the course workspace,
  now also extracting stated teaching hours.
- Class estimation: budget from official or estimated hours, capacity from the term
  calendar, model-grouped allocation with a deterministic fallback, real dates.
- The full plan edit surface, and approval.
- Per-class workspace with topics, subtopics, objectives, neighbours and recordings.
- Generation, review, regeneration and retry of all seven material kinds, with
  provenance (provider, model, prompt version) recorded per item.
- A real downloadable `.pptx` per class.
- Recording from a class, linking to it automatically; linking existing lectures
  after the fact.
- Planned-vs-taught comparison with evidence and timestamps.
- Teaching progress with schedule and coverage kept separate.
- Authorisation: teacher-only, owner-only, verified by tests.

## 8. What remains incomplete

Ordered by how much it matters.

1. **The app still points at the old database.** The schema is applied and verified on
   the Docker database, but `DATABASE_URL` in `.env` still names the original server,
   which is 22 migrations behind and has none of the new tables. One line has to
   change before any of this is reachable in the UI:
   ```
   DATABASE_URL=postgresql://audaxity:$env:AUDAXITY_DB_PASSWORD@127.0.0.1:5433/audaxity
   ```
   The new database is empty, so a fresh teacher account and course are needed. Note
   that `official_hours` is only captured when a syllabus version is confirmed, so a
   syllabus has to be re-uploaded for the planner to use printed hours rather than
   estimates.
2. **Material generation runs in the web process** via FastAPI `BackgroundTasks`. A
   restart or redeploy mid-generation leaves the material `generating`;
   `reclaim_stalled` turns that into a retryable failure when the class workspace is
   opened, after a 15-minute threshold. A durable queue with a separate worker is
   still the real fix — it was roadmap item 1.2 and is untouched.
3. **Lecture processing is still synchronous.** This work did not change it. A
   full-length lecture recorded from a class workspace will still hit the client
   timeout the audit described. The planner and materials are unaffected, but the
   "record from the class" path inherits that defect.
4. **The frontend API base URL is still hard-coded** to `http://127.0.0.1:8000`.
5. **No live-model validation of plan or material quality.** The schemas guarantee
   shape, not teaching quality. Nobody has yet read a generated deck for a real
   syllabus and judged it. That is the single most important next check, and it needs
   a configured provider and a real syllabus PDF.
6. **No PPT editing.** A teacher can regenerate or download and edit in PowerPoint;
   there is no in-app slide editor. Deliberate: an editor is a large build and
   PowerPoint already exists.
7. **Plan versions are not diffable.** Re-proposing supersedes the old draft; there is
   no side-by-side comparison of two plans.
8. **`official_hours` only appears on newly confirmed syllabus versions.** Existing
   confirmed versions have null hours, so their plans will be fully estimated until
   the syllabus is re-uploaded and re-confirmed.
9. **No student-facing view of the plan.** Students do not see the schedule. Not asked
   for, and worth deciding deliberately.
10. **`docker-compose.dev.yml` is for development only.** It uses a throwaway password
    and binds to localhost. Production still has no deployment configuration for the
    backend at all, which the audit flagged and this work did not address.
11. **`npm install` was required**: `mermaid` and `katex` were declared in
    `package.json` but missing from `node_modules`, which broke `typecheck` before I
    ran it. Worth knowing that the checkout had drifted.

---

## 9. Suggested next step

Apply the migration, then run one real course end to end with a provider configured:
upload a real syllabus PDF, confirm it, generate a plan, read the assumptions, approve
it, and generate a deck for class 1. The arithmetic, the plumbing and the
authorisation are tested; what is untested is whether the grouping and the slides are
good enough for a teacher to walk into a classroom with. That question needs a real
syllabus and a teacher's judgement, not another test.
