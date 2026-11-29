# Audaxity — Complete Project Context and Handover

**Prepared:** 28 November 2026
**Purpose:** hand the full working context of the Academic Intelligence Platform to a new Claude Code conversation, so development can continue without the product being re-explained.
**Scope of evidence:** this document is written from one long working session (audit → teacher dashboard build → migration → debugging → class content generation → deck quality → commit/push → live test) plus direct inspection of both repositories. Where something was only discussed and not built, it says so. Where something is unverified, it says so.

---

## 1. What Audaxity is

### Company
- **Audaxity Technologies Pvt. Ltd.**
- Incubated at **V-NEST, VIT Chennai**.
- **Pulkit Taneja — CEO** (the user in this conversation).
- **Manan Dudeja — CTO** (co-founder; was about to start working on the pushed `main` branch).
- Two founders, no other engineers. Everything in this document is built and maintained by the two of them.

### Product
The internal name used across the code and reports is the **Academic Intelligence Platform (AIP)**. It is a web application for **higher-education and coaching-institute teachers**, with a **student-facing side** that consumes what teachers produce.

### The problem being solved
A teacher is handed an official syllabus and a timetable, and then left alone with three hard questions:

1. **How do I fit this syllabus into the classes I actually have?** (Syllabus says 45 hours; the term gives 36 classes of 60 minutes.)
2. **What exactly do I teach in class 7, and what material do I walk in with?** Preparing a projector deck plus notes for every class is hours of work per class, every week.
3. **Am I on track?** Not "have I held the classes" — *have the syllabus topics actually been covered*, with evidence.

Audaxity's answer: upload the official syllabus once, and the platform structures it, estimates a class-by-class teaching plan against the real timetable, generates the teaching material for each class (a projector deck plus supporting documents), and then — from recordings of the lectures that were actually delivered — measures real syllabus coverage with transcript evidence rather than self-reported progress.

### Target users
- **Primary: the teacher / professor / faculty member.** College lecturers and coaching-institute faculty in India. This is who the product is being built for right now.
- **Secondary: the student.** Enrolled students consume approved lecture notes, syllabus-aligned study material, quizzes, flashcards, past papers, a study planner and progress/mastery views.
- **Tertiary: the institution.** There is institution-oversight and delivery-dashboard work already in the codebase (commit `bd690f1`).

### What we ultimately want to build
A teacher's whole semester lives in Audaxity: syllabus in, plan agreed, material generated per class, lectures recorded, coverage measured, students served from the same source of truth — and the standard of what reaches students does not depend on which teacher produced it.

---

## 2. What the product is trying to achieve — the complete workflow

The intended teacher journey, end to end, in the order the product walks through it:

```
1. Create course        name, code, semester, department,
                        term start/end, classes per week, minutes per class
          ↓
2. Upload syllabus      PDF/DOCX of the official syllabus
          ↓
3. Structure it         AI extracts units → topics → subtopics, with official hours
          ↓
4. Confirm the version  teacher reviews and confirms; a confirmed version is the
                        single source of truth for planning and coverage
          ↓
5. Propose a plan       the planner estimates class-by-class allocation against the
                        real calendar and timetable → a DRAFT plan
          ↓
6. Edit and approve     teacher reorders, moves topics, adds/removes classes,
                        reschedules → then APPROVES. One approved plan per course.
          ↓
7. Per class, generate  teaching PDF + projector PPT (+ notes, examples, practice,
   material             activities, recap, assignment) from that class's topics
          ↓
8. Teach + record       record or upload the lecture from inside the planned class,
                        so the recording is linked to that class
          ↓
9. Transcribe + align   Whisper transcript → syllabus alignment with verbatim
                        evidence → per-topic coverage status
          ↓
10. Progress dashboard  two separate readings: schedule progress (classes held) and
                        syllabus coverage (what recordings prove was taught)
          ↓
11. Students consume    approved notes, material, quizzes, flashcards, planner,
                        mastery/progress
```

### Purpose of each major feature, and how they connect

| Feature | Why it exists | What it depends on | What depends on it |
|---|---|---|---|
| Course + delivery settings | The planner cannot estimate anything without classes/week and minutes/class; term dates put real dates on the plan | — | Planner, dashboards |
| Syllabus upload + structuring | Turns a PDF into addressable topics with official hours | Course | Planner, coverage, student material |
| Syllabus confirm | Freezes one authoritative version | Structured syllabus | Everything downstream |
| Teaching planner | Answers "can I fit it, and in what order" | Confirmed syllabus + timetable | Classes, materials, schedule progress |
| Plan approval (one per course) | A draft must not silently drive real teaching | Plan | Class workspace, materials |
| Class materials | Removes the per-class preparation burden; standardises what students get | Approved plan + class topics | Teaching, student delivery |
| Lecture recording + transcription | Captures what was *actually* said | Course (optionally linked to a planned class) | Coverage, notes |
| Syllabus alignment / coverage | Replaces self-reported progress with evidence | Transcript + confirmed syllabus | Progress dashboard, class delivery comparison |
| Teaching dashboard | One screen that says what is waiting on the teacher | All of the above | — |
| Student workspace | Consumes approved output | Approved notes/material | — |

The connective idea: **the confirmed syllabus is the spine.** The plan indexes into it, the materials are generated from slices of it, and coverage is measured against it. Nothing in the teacher flow is allowed to invent topics that are not in it — the planner raises `UnusablePlan` if the model drops or invents a topic.

---

## 3. Product requirements (as discussed and emphasised)

### 3.1 Teacher dashboard (the five-phase brief the user gave)
The brief the user pasted asked for, in phases:

1. **Teacher dashboard** — a teaching home that shows every course, what has been taught, and what is waiting on the teacher.
2. **Course creation with academic fields** — semester, department, term dates, classes per week, class duration.
3. **Syllabus upload and analysis** — reuse the existing one, do not rebuild.
4. **Intelligent class estimation + teaching planner** — estimate how many classes the syllabus needs against the real timetable, and allocate topics across them.
5. **Class-wise content delivery** — each class gets its own workspace.
6. **AI content generation with PPT priority** — the deck is the first-class artefact.
7. **Integration with existing lecture recording** — record from inside a planned class.
8. **Teaching-progress dashboard** — schedule vs syllabus coverage.

**Explicit constraint from the user, repeated:** *"Do NOT rebuild these features… Your task is to UPGRADE the existing teacher experience, not build an entirely new application."* Auth, recording, syllabus upload and the existing planner were to be **extended, never rebuilt**.

### 3.2 Syllabus upload and structuring
- Accepts PDF/DOCX of the official syllabus.
- Extraction is configurable: `SYLLABUS_PDF_EXTRACTION` is `"native"` (PyMuPDF) or `"docling"`. **Default is `native`** because Docling took over 12 minutes on a real syllabus while native took 0.89 s.
- Structuring produces units → topics → subtopics, each with **official hours** where the syllabus states them (`hours` field on the schema).
- Multiple uploaded versions can exist; exactly one is **confirmed**.
- A corrupt file must produce a clean `422`, not a `500`.

### 3.3 Class planning
- Estimation is budget-based: `DEFAULT_TOPIC_MINUTES = 20`, `DEFAULT_SUBTOPIC_MINUTES = 8`, `MAX_TOPIC_MINUTES = 1200`.
- Calendar capacity comes from term dates + classes/week, using `WEEKDAY_PATTERNS` for which weekdays a given cadence falls on.
- Two allocation paths: `allocate_with_model` (LLM) and `allocate_deterministically` (fallback). The model path **raises `UnusablePlan` if any topic is dropped or invented**, and the deterministic path takes over.
- Topics are passed to the model as **integer indexes, not UUIDs** (the model mangled UUIDs).
- `propose` **always** produces a `draft`. Approval is a separate, explicit teacher action.
- **One approved plan per course**, enforced in the database by a partial unique index.
- Class kinds: `lecture`, `revision`, `assessment`, `buffer`. Class statuses: `planned`, `completed`, `cancelled`.
- Teacher can: reorder, move a topic between classes, add a class, delete a class, set a class's topics, reschedule the whole plan.

### 3.4 Teaching material generation — and the quality requirement
This is where the most important product thinking in the session happened.

**What the user said, in their words:** the generated material *"is not of good level"*; a PDF that explains concepts **to the teacher** is low value because *"they know [the subject], they just need a plan how it will be covered and how can they timely covered"*; and the deck must be *"good ppt like it can be teach in front of 70 people"*. Plus: **"standardise the content being delivered to students."**

The requirements that follow from that, and that the prompts were rewritten to enforce:

- **The deck is the primary artefact**, not the PDF. It is projected in front of ~70 students.
- **The teaching document is a plan, not a tutorial.** Its value is sequencing, timing, what to put on the board, what to ask, where students get stuck — not an explanation of material the teacher already knows.
- **Timing must be explicit.** Every slide carries a minute budget; the class has a duration; the material must say how the time is spent.
- **Slides must be projectable:** large type, few words. Enforced in the schema — `SlideHeading` max 70 chars, `SlideBullet` max 80 chars, ~5 bullets a slide, 14 permitted layouts, each slide carries `minutes` and an optional `visual`.
- **Headings must be claims, not labels.** "Why databases replaced flat files", not "Introduction". This required an explicit label→claim rewrite table and a verb test in the prompt; the first prompt revision did not take, the second did.
- **Standardisation:** the same section structure, the same artefact set and the same quality bar regardless of teacher or subject.
- **Slide budget is derived from class duration** — the prompt states `aim for about {slide_budget} slides. A {duration}-minute class cannot carry more.`

The teaching PDF has a fixed **section structure A–H** (rendered by `app/ai/export/teaching_pdf.py`), with the answer key forced onto its own page so it is not projected or handed out by accident.

**Material kinds** (`MATERIAL_KINDS` in `app/models/teaching_plan.py`, in this order, `teaching_pdf` first deliberately):
`teaching_pdf`, `notes`, `ppt`, `examples`, `practice`, `activities`, `recap`, `assignment`.
**Material statuses:** `pending`, `generating`, `ready`, `failed`.

### 3.5 Lecture recording, transcription, mapping
- Existing feature; **extended, not rebuilt**. `app/api/v1/lectures/router.py` gained an optional `planned_class_id` and a `checked_planned_class` guard, so recording from inside a class links the lecture to that class.
- Transcription: **faster-whisper**, `base` model, CPU, `int8`.
- Alignment: embeddings (`BAAI/bge-small-en-v1.5`, 384-dim) + retrieval over syllabus chunks, producing per-topic coverage with **verbatim transcript evidence**.
- Coverage statuses rank as: not covered → mentioned → partially covered → covered. `TAUGHT_AT = STATUS_RANK["partially_covered"]` is the threshold for "taught" in class-delivery comparison.

### 3.6 Progress tracking and dashboards
A product decision the user's brief and the UI both insist on: **schedule progress and syllabus coverage are two different readings and must never be merged into one number.**

- **Schedule:** planned / held / still to teach / behind schedule (past its date, not marked held) / completion %.
- **Syllabus:** total topics / taught / partly taught / only mentioned / no evidence / weighted coverage %.
- Stated in the UI: *"A class marked as held but never recorded contributes nothing here, by design."*
- The teaching home computes a **`next_step`** per course (`upload_syllabus`, `set_timetable`, `propose_plan`, `approve_plan`, `teach_next_class`, `review_notes`) and the dashboard's primary button goes straight there.

---

## 4. Technical architecture

### 4.1 Repositories
- **Backend:** `D:\startupf\academic-ai-backend` — FastAPI, Python, `uv`-managed (`pyproject.toml` + `uv.lock`).
- **Frontend:** `D:\startupf\academic-ai-frontend` — React Router 8 (SSR), Vite, Tailwind 4, TypeScript.
- **Reports:** `D:\startupf\audit-reports` — the audit deliverables (not a git repo of its own as far as was established).

### 4.2 Backend stack
- **FastAPI.** Note for anyone enumerating routes: FastAPI nests included routers via `_IncludedRouter`, so walking `app.routes` understates the API. Use `app.openapi()["paths"]`.
- **SQLAlchemy 2** + **Alembic** migrations.
- **PostgreSQL 18 with pgvector**, running in Docker (`pgvector/pgvector:pg18`).
- **pydantic-settings** for configuration (`app/core/config.py`).
- JWT auth, `HS256`, 60-minute access tokens, argon2id password hashes.

### 4.3 AI / ML
- **LLM provider chain:** Gemini → Groq → Ollama, behind `app/ai/llm/llm_client.py`. It supports `record_calls()` so generated artefacts carry provenance (which provider/model actually produced them).
- **Transcription:** faster-whisper `base`, CPU, int8.
- **Embeddings:** sentence-transformers `BAAI/bge-small-en-v1.5`, 384 dimensions, loaded under a `_LOAD_LOCK`, with `warm_embedding_model()` called from a lifespan warm-up thread in `app/main.py` (skippable with `AUDAXITY_SKIP_MODEL_WARMUP=1`).
- **Document extraction:** PyMuPDF (default) and Docling (opt-in).
- **Retrieval settings:** `SYLLABUS_TOP_K` (default 10, max 40), `SYLLABUS_CHUNK_SIZE` 1800, `SYLLABUS_CHUNK_OVERLAP` 200.

### 4.4 File generation and storage
- **PDF:** `reportlab` platypus — `app/ai/export/teaching_pdf.py` (`render_teaching_pdf`, sections A–H, text escaped via `escape_note_text`). Also `pdf_generator.py`, `html_renderer.py`, `text.py` in the same package.
- **PPTX:** `python-pptx` — `app/ai/materials/ppt_builder.py`.
- **Storage:** files on disk under `outputs/class_materials` (`MATERIAL_DIR` in `app/services/class_material_service.py`). Downloads go through `resolved_file`, which performs **path containment** checks, and `MEDIA_TYPES` in the API is keyed by file extension.

### 4.5 Generation pipeline (class materials)
1. `claim` — takes the material row with an **attempt token** so two requests cannot generate the same material twice.
2. `run_generation` — multi-pass LLM generation with **completeness validation** (`MIN_TOPIC_CHARS = 400` per topic in the teaching document).
3. `_publish` / `_fail` — terminal states.
4. `reclaim_stalled` — anything stuck in `generating` for more than `STALL_AFTER` (15 minutes) is reclaimable.
5. Runs in FastAPI **`BackgroundTasks`**, *not* a durable worker queue. This is a known limitation (§7).

Prompt modules: `app/ai/materials/prompts.py` (`PROMPT_VERSION = "materials-1"`; `CONTEXT`, `NOTES_PROMPT`, `PPT_PROMPT` ≈6.9 k chars, `EXAMPLES_PROMPT`, `PRACTICE_PROMPT`, `ACTIVITIES_PROMPT`, `RECAP_PROMPT`, `ASSIGNMENT_PROMPT`, a `PROMPTS` registry, plus `TOPIC_PROMPT` and `FRAMEWORK_PROMPT` for the multi-pass teaching document). Planner prompts: `app/ai/planner/prompts.py` (`PLAN_PROMPT`, `PROMPT_VERSION = "planner-1"`).

### 4.6 Database constraints worth knowing
- `uq_teaching_plan_approved_course` — partial unique index on `(course_id)` `WHERE status = 'approved'`. Declared with **both** `postgresql_where` **and** `sqlite_where`; the SQLite variant was missing at first and a test caught it.
- `ck_class_material_kind` — CHECK constraint over `MATERIAL_KINDS`, declared in both the model and the migration.
- Class sequence renumbering uses a **two-phase negative-then-final** update, because SQLAlchemy batches `executemany` and a naive renumber collided with its own unique constraint.

### 4.7 Frontend architecture
- React Router 8 with SSR, file-based route config in `app/routes.ts`.
- A `useResource` hook is the data-fetching primitive; API clients live in `app/lib/api/*`.
- Teacher routes: `/teach` (home), `/teach/courses` (list + create), `/teach/courses/:courseId` (tabbed: Overview, Syllabus, Teaching plan, Classes, Progress), `/teach/classes/:planned_class_id` (class workspace).
- Styling: Tailwind 4 plus a dedicated `app/teaching.css`.
- **Node version:** the dev machine runs Node 20 while React Router wants `>22.22`. It warns but builds and runs.

### 4.8 API surface — `app/api/v1/teaching.py` (19 endpoints)
```
GET    /overview
GET    /courses/{course_id}/progress
GET    /courses/{course_id}/plan
GET    /courses/{course_id}/plannable-topics
POST   /courses/{course_id}/plan/propose
POST   /courses/{course_id}/plan/approve
POST   /courses/{course_id}/plan/reschedule
POST   /courses/{course_id}/plan/classes
POST   /courses/{course_id}/plan/topics/move
GET    /classes/{planned_class_id}
PATCH  /classes/{planned_class_id}
DELETE /classes/{planned_class_id}
PUT    /classes/{planned_class_id}/topics
GET    /classes/{planned_class_id}/delivery
GET    /classes/{planned_class_id}/materials
GET    /classes/{planned_class_id}/materials/{kind}
POST   /classes/{planned_class_id}/materials/{kind}
GET    /materials/{material_id}/download
POST   /lectures/{lecture_id}/planned-class
```

### 4.9 Local environment
- **Database:** `docker-compose.dev.yml` runs `pgvector/pgvector:pg18` as container `audaxity-pg`, published on **`127.0.0.1:5433`**, password from `${AUDAXITY_DB_PASSWORD:?...}` (required, no default).
  - The volume **must** mount at `/var/lib/postgresql`, **not** `/var/lib/postgresql/data` — PG18 crash-loops otherwise.
  - `DATABASE_URL` must use **`127.0.0.1`**, not `localhost` — see §7.
- **Backend:** `uvicorn app.main:app --host 127.0.0.1 --port 8000`. Takes ~12 s to answer the first request because of the model warm-up.
- **Frontend:** `npm run dev` → `http://localhost:5173`.

---

## 5. Implementation status

### ✅ Completed and verified working end to end
- Teacher dashboard (`/teach`) with cross-course totals, per-course cards, `next_step` routing.
- Course creation and editing with academic + delivery fields.
- Syllabus upload, native PDF extraction, AI structuring with official hours, version confirm, corrupt-file `422`.
- Teaching planner: estimation, model allocation with `UnusablePlan` guard, deterministic fallback, draft→approve, reorder, move topic, add/delete class, set class topics, reschedule.
- One-approved-plan-per-course enforced in the database.
- Class workspace with topics, delivery comparison and materials.
- Material generation for all 8 kinds, with claim/attempt-token, multi-pass generation, completeness validation, stall reclaim, path-contained download.
- Teaching PDF render (sections A–H) and PPTX render — **real files, opened and inspected**.
- Lecture recording linked to a planned class (optional `planned_class_id`).
- Teaching progress dashboard with the two-reading split.
- Rewritten PPT prompt (claims-as-headings, minute budgets, slide budget from duration, layout/length limits) — **verified to take effect on a second prompt revision**, and decks were generated for classes 2–5 to check consistency.
- Migrations applied; demo data migrated to the pgvector database with **byte-identical argon2id hashes** (so existing demo logins still work); students enrolled, courses reassigned.
- Tests: `tests/test_teaching_planner.py` (44 tests), `tests/test_teaching_document.py` (13 tests).
- Seed script `scripts/seed_teaching_demo.py` — idempotent, makes **no model calls**, renders real PDF/PPTX through the product's own renderers.
- Everything committed and **pushed directly to `main`** in both repos (backend head `d323232`, frontend head `b06d734`).
- The full stack was started and verified live on 28 Nov 2026: 25 users, 6 courses, 3 plans, 107 classes, 9 materials intact.

### ⚠️ Partially implemented / works but not good enough
- **Deck quality.** Much better after the prompt rewrite, but see §7 — pacing does not sum to class duration.
- **Syllabus coverage recall.** Only **7 of 93 topics** were actually verified at `SYLLABUS_TOP_K=10`. The mechanism works; its recall is unmeasured.
- **Material generation durability.** Correct, but runs in `BackgroundTasks`; a process restart loses in-flight work (stall reclaim mitigates, does not solve).
- **Lecture processing.** Still synchronous.

### 📋 Planned / discussed, not built
- Deterministic server-side slide pacing (offered; the user has not accepted it yet).
- Raising / tuning `SYLLABUS_TOP_K` with a measured recall test.
- Material **versioning on regenerate** — regenerating currently replaces.
- Setting up the user's own real course (referred to as **DSA101**) for a genuine end-to-end test.
- A durable job queue for generation and transcription.
- `connect_timeout` on the SQLAlchemy engine.

### 🔴 Known broken / wrong
- **Deck pacing does not add up.** Measured across five generated decks: **53 / 56 / 84 / 60 / 66 minutes against a 60-minute class.** Class 3 of DEMO-COA-PHY is the worst case at 84/60.
- **`/health` stays green when the database is unreachable**, because there is no `connect_timeout` and nothing in the health check actually touches the database.

### ❓ Unknowns / assumptions (explicitly labelled)
- No load testing, no concurrency testing beyond the attempt-token path.
- No measurement of LLM cost per class or per course.
- Deck quality has been judged by inspection, not by any teacher other than the founders. **At the time this document was written the user had just been handed the running stack to test and had not yet reported back.**
- Nothing is known about production hosting, CI, or deployment — none was set up in this session.

---

## 6. Previous discussions and decisions

### Decisions taken, with reasons
| Decision | Reason |
|---|---|
| **Extend, never rebuild** auth, recording, syllabus upload, planner | The user's explicit instruction, twice. The existing features work and have data behind them. |
| The **deck is the primary artefact**, the teaching document is a **plan** not a tutorial | The teacher already knows the subject; what they lack is sequencing and timing. The user's own words. |
| **Headings must be claims, not labels** | A slide titled "Introduction" teaches nothing from 15 metres away. Enforced with a label→claim rewrite table plus a verb test in the prompt. |
| **Schedule progress and syllabus coverage stay separate numbers** | Merging them would let "I held the class" masquerade as "the syllabus was covered". |
| A proposed plan is **always a draft** | The model's allocation must never silently become official teaching. |
| **One approved plan per course**, enforced in the DB | Application-level checks race. |
| Planner raises **`UnusablePlan`** if the model drops/invents a topic, then falls back to deterministic | Silent topic loss is worse than a boring allocation. |
| Topics given to the model as **integer indexes** | The model corrupted UUIDs. |
| **PyMuPDF native extraction by default**, Docling opt-in | 0.89 s vs >12 min on a real syllabus. |
| **Docker pgvector image** rather than installing pgvector on their Windows PostgreSQL 18.3 | pgvector was not available for that server; a partial migration was explicitly avoided. |
| `DATABASE_URL` pinned to **`127.0.0.1`** | `localhost` resolves to `::1`, Docker publishes IPv4 only, libpq has no connect timeout → 130-second queries. |
| Embeddings computed **before** taking the `FOR UPDATE` lock, with a fingerprint re-check | Holding a row lock across an ML call froze the whole course. |
| Seed script makes **no model calls** | A seed must be deterministic, offline and idempotent. |
| **Push directly to `main`** | The user's instruction, so the co-founder could start working. |

### Approaches considered and rejected
- **Scheduling the audit for 4:01 AM IST, 22 Nov 2026** — the user initially asked for this, then overrode it with *"leave itt start noww"*. Work began immediately.
- **Installing pgvector into the existing Windows PostgreSQL 18.3** — abandoned when the extension turned out to be unavailable; the work stopped rather than half-migrating.
- **Docling as the default PDF extractor** — rejected on speed. A thread timeout was considered and rejected too, because `_docling` holds `DOCLING_LOCK`, so a timed-out call would poison subsequent ones.
- **Naive sequential renumbering of class sequences** — rejected after it collided with its own unique index under SQLAlchemy's batched `executemany`; replaced with two-phase negative renumbering.
- **Claude generating the decks** — firmly rejected by the user (see below).

### Requirements the user emphasised hardest
- *"Be brutally honest."* The audit had to distinguish four levels: **exists in code / works / usable by a real user / ready for a paying customer.**
- *"Do not report a workflow as successful unless you have actually tested it."* / *"Do not claim success without testing actual generated files."* / *"Never fabricate test results. Never use fake data to claim successful end-to-end functionality."*
- *"Never reset or delete the existing database. Never delete seeded demo accounts. Never delete existing demo courses or records. Never run destructive migrations."*
- *"Never expose API keys, passwords or secret environment variable values."* Demo credentials are **local test credentials only** and must not appear in reports, logs, commits or screenshots.
- *"Never hardcode fake production data."*
- **The product's own model must do the generating, not Claude.** In the user's words: *"you will not generate deckk i will give syllabus and then model will generate think this service is live you will not api call will happend and my modelll wil generate man."* This corrected a real misunderstanding mid-session and is the single most important constraint on how deck quality is improved: **improve prompts, schemas, validation and renderers — never hand-author content.**

---

## 7. Current problems

### 7.1 Deck pacing does not sum to the class duration — **highest-value open quality bug**
Across the five decks generated for DEMO-COA-PHY classes 1–5, the per-slide minute badges total **53, 56, 84, 60, 66** minutes against a **60-minute** class. Class 3 (84/60) is the known bad case.

The prompt asks the model to budget minutes and to aim for a slide count derived from duration, but nothing **enforces** the total. The offered fix — **deterministic server-side pacing**: let the model propose relative weights or raw minutes, then normalise/redistribute server-side so the total equals the class duration, and surface any slide the model over-budgeted — has not yet been accepted by the user. The specific question put to them was whether 84/60 **reads as obviously wrong in the UI** or slips past, because that decides whether this is fixed deterministically or left to the teacher's judgement.

### 7.2 Model-versus-renderer boundary
The user's correction (§6) draws a hard line:
- **The model** produces structured content (slide objects, topic briefs, frameworks) — always, at request time, through the real provider chain.
- **The platform** produces determinism: schemas that bound length and layout, validation that rejects incomplete output, renderers that lay it out, and pacing arithmetic.

Anything that looks like hand-authored content is a defect. The one existing exception, which must be stated whenever quality is judged: **the seeded DEMO-COL-DBMS course's syllabus, lesson and slide content is hand-written demo material.** The *files* are real (rendered by the product's own renderers), but **deck quality must never be judged from that course** — only from a deck generated live.

### 7.3 Content quality, still open
- The teaching document is now plan-shaped rather than tutorial-shaped, but how useful it is to a teacher who is not a founder is unmeasured.
- Consistency across subjects (DBMS vs physics) and across topic counts was spot-checked on classes 2–5 only.
- No rubric exists. There is no automated check that a deck is "teachable"; validation currently covers completeness and field lengths, not pedagogy.

### 7.4 Visual design, diagrams, slide planning
- Slides carry an optional `visual` field and the teaching PDF marks **DRAW** boxes for what should go on the board, but **no diagrams are actually generated** — there is no image or diagram pipeline. A "visual" is a textual instruction.
- 14 layouts exist in the schema; whether the model picks them well across subjects has not been measured.
- Slide planning is single-pass per deck: the model decides the whole deck's shape at once. Whether a plan-then-fill two-pass (as the teaching document does) would be better has not been tried.

### 7.5 Other unresolved issues
- **Generation is not durable** — `BackgroundTasks`, not a worker queue.
- **Lecture processing is synchronous.**
- **No `connect_timeout` on the engine, and `/health` stays green while the database is down** — the worst kind of green.
- **No material versioning** — regenerating a material replaces the previous file.
- **Coverage recall unmeasured** — 7 of 93 topics verified at `SYLLABUS_TOP_K=10`.
- **Node 20 vs React Router's `>22.22`** — warns on every install/build.
- **Docker Desktop shut itself down twice** during the session, killing the database and leaving the backend holding a stale connection pool. If the backend starts erroring, check the container *and* restart the backend.

---

## 8. Important constraints

### Must not be broken
- **Authentication** — do not replace or rebuild it.
- **Lecture recording and upload** — extend only.
- **Syllabus upload and structuring** — extend only.
- **The existing planner** — extend only.
- **Student workspace, quizzes, flashcards, past papers, study planner, mastery** — all pre-existing and working.
- **Institution oversight / delivery dashboard** — pre-existing.

### Data that must be preserved
- The pgvector database at `127.0.0.1:5433` currently holds **25 users, 6 courses, 3 plans, 107 classes, 9 materials**.
- **Never** reset, reseed-over, truncate or delete it. No destructive migrations.
- Demo accounts and demo courses must survive every change. Their password hashes were migrated byte-identically on purpose.

### Architectural constraints
- The **confirmed syllabus is the only source of truth** for planning and coverage. Nothing may invent topics outside it.
- **Never hold a database row lock across an ML call.** This caused a real freeze; the fix pattern is: do the ML work first, then lock, then re-check a fingerprint.
- **Partial indexes and CHECK constraints must be declared for both PostgreSQL and SQLite**, since tests run on SQLite.
- **File downloads must stay path-contained** (`resolved_file`).
- Model-generated allocations are **validated, not trusted** — drop/invent → `UnusablePlan` → deterministic fallback.

### Development preferences observed in this session
- Deliver a written report alongside substantial work (the pattern established by five such reports).
- Verify by actually running things and opening actual generated files; report failures with real output.
- Say plainly what is not done or not verified.
- Secrets never reach reports, logs or commits.
- Git identity for commits: `pulkittaneja09`.
- Windows/PowerShell development machine; paths are `D:\startupf\...`.

---

## 9. Repositories and important files

### Backend — `D:\startupf\academic-ai-backend` (head `d323232`, clean, pushed to `main`)

**Models**
- `app/models/teaching_plan.py` — `TeachingPlan`, `PlannedClass`, `PlannedClassTopic`, `ClassMaterial`; `CLASS_KINDS`, `CLASS_STATUSES`, `MATERIAL_KINDS`, `MATERIAL_STATUSES`, `uq_teaching_plan_approved_course`, `ck_class_material_kind`.
- `app/models/course.py`, `lecture.py`, `syllabus.py`, `syllabus_unit.py` — modified (delivery fields, planned-class link).

**Services**
- `app/services/teaching_plan_service.py` — `propose`, `approve`, `_apply_order`, `_renumber`, `add_class`, `set_class_topics`, `move_topic`, `reschedule`.
- `app/services/class_material_service.py` — `claim`, `run_generation`, `_publish`, `_fail`, `reclaim_stalled` (`STALL_AFTER` 15 min), `resolved_file`, `_build_teaching_document`, `_next_class`, `MATERIAL_DIR`.
- `app/services/teaching_dashboard_service.py` — `teaching_overview`, `course_teaching_progress`, `_coverage_by_course`, `_next_step`.
- `app/services/class_coverage_service.py` — `class_delivery`, `_descendants`, `TAUGHT_AT`.
- `app/services/syllabus_document_service.py` — modified: `embedding_inputs()`, `checked_hierarchy()`, embeddings computed before the lock with a fingerprint check.

**AI**
- `app/ai/planner/estimation.py` — `build_budgets`, `session_dates`, `calendar_capacity`, `allocate_with_model`, `allocate_deterministically`, `propose_plan`, `UnusablePlan`.
- `app/ai/planner/prompts.py` — `PLAN_PROMPT`, `PROMPT_VERSION = "planner-1"`.
- `app/ai/materials/prompts.py` — **the file to change for deck quality.** `PPT_PROMPT` (~6.9 k chars) plus the other seven kind prompts, `PROMPTS` registry, `TOPIC_PROMPT`, `FRAMEWORK_PROMPT`, `PROMPT_VERSION = "materials-1"`.
- `app/ai/materials/generation.py` — generation orchestration.
- `app/ai/materials/ppt_builder.py` — python-pptx renderer.
- `app/ai/materials/teaching_document.py` — `TopicBrief`, `capacity_note`, `explain_topic`, `build_framework`, `build_teaching_document`, `MIN_TOPIC_CHARS = 400`.
- `app/ai/export/teaching_pdf.py` — `render_teaching_pdf`, sections A–H, `escape_note_text`.
- `app/ai/llm/llm_client.py` — provider chain + `record_calls()`.
- `app/rag/embeddings.py` — `_LOAD_LOCK`, `warm_embedding_model`.
- `app/ai/syllabus/structurer.py` — modified.

**API / schemas / core**
- `app/api/v1/teaching.py` — the 19 endpoints above; `MEDIA_TYPES` by extension.
- `app/api/v1/syllabus/router.py` — `discard_upload()` (fixes the corrupt-PDF 500).
- `app/api/v1/lectures/router.py` — `checked_planned_class`, optional `planned_class_id`.
- `app/schemas/teaching_plan.py` — `SlideBullet` (80), `SlideHeading` (70), 14 layouts, `minutes`, `visual`.
- `app/schemas/class_material.py` — `TeachingDocument`.
- `app/schemas/course.py`, `app/schemas/syllabus_document.py` (`hours`).
- `app/core/config.py` — `SYLLABUS_PDF_EXTRACTION`, `SYLLABUS_TOP_K`, chunking, mastery thresholds, JWT.
- `app/main.py` — lifespan warm-up thread, `AUDAXITY_SKIP_MODEL_WARMUP=1`.

**Migrations, infra, tests, scripts**
- `alembic/.../m9f0a1b62384_add_teaching_planner.py`
- `alembic/.../n0a1b2c3d4e5_add_teaching_pdf_material_kind.py`
- `docker-compose.dev.yml`
- `tests/test_teaching_planner.py` (44), `tests/test_teaching_document.py` (13)
- `scripts/seed_teaching_demo.py`, `scripts/seed_demo.py`

**Reports already in the repo root**
`AUDAXITY_TEACHER_DASHBOARD_IMPLEMENTATION.md`, `AUDAXITY_SYLLABUS_UPLOAD_DEBUG_REPORT.md`, `AUDAXITY_CLASS_CONTENT_GENERATION_REPORT.md`, plus older `SYLLABUS.md`, `MASTERY.md`, `EVALUATION.md`, `STUDENT_*.md`.

### Frontend — `D:\startupf\academic-ai-frontend` (head `b06d734`, clean, pushed to `main`)
- `app/lib/api/teaching.ts` — teaching API client, `KIND_LABELS`, `classDate`, `OverviewCourse`, `CourseProgress`.
- `app/components/workspace/teacher-shell.tsx` — `TeacherShell`, `Stat`.
- `app/components/workspace/teaching-plan.tsx` — `TeachingPlanWorkspace`.
- `app/components/workspace/class-materials.tsx` — material generation + download UI.
- `app/routes/teach.tsx` — teaching home, `nextStepLink()`.
- `app/routes/teach-courses.tsx` — course list + creation form.
- `app/routes/teach-course.tsx` — five-tab course view, `Delivery`, `Classes`, `Progress`.
- `app/routes/teach-class.tsx` — the class workspace.
- `app/teaching.css`
- Modified: `app/routes.ts`, `app/root.tsx`, `app/lib/types.ts`, `app/lib/api/academic.ts`, `app/components/workspace/{record-audio,teacher-tools,student-shell}.tsx`, `app/routes/dashboard.tsx`.

### Reports — `D:\startupf\audit-reports`
`AUDAXITY_PRODUCT_AUDIT.md` (19 sections), `AUDAXITY_FEATURE_MATRIX.md`, `AUDAXITY_30_DAY_ROADMAP.md`, `_audit_brief.md`, `_progress.md`.
**Caveat recorded at the time:** the original audit was partly based on a **stale frontend checkout** (`da9b8c4` while the repo had moved to `f0c3366`), so it understated the syllabus UI and student screens. This was corrected in writing, but if you read the audit, read it with that in mind.

---

## 10. Demo environment

**Start order:** Docker Desktop → `docker start audaxity-pg` (wait for healthy) → backend `uvicorn app.main:app --host 127.0.0.1 --port 8000` (first request ~12 s) → frontend `npm run dev` → `http://localhost:5173`.

**Credentials:** all demo accounts share one password, defined as the `DEMO_PASSWORD` constant in `scripts/seed_demo.py`. **It is deliberately not written in this document.** Read it from that file. It is a **local test credential only** and must never appear in reports, logs, commits, screenshots or anything pushed.

**Teacher accounts used for verification**

| Account | Course | State |
|---|---|---|
| `professor@demo-college.example` | **DEMO-COL-DBMS** | Syllabus confirmed, plan approved, 5 classes, 0 held. Class 1 has `teaching_pdf` + `ppt` ready. Classes 2–5 intentionally empty so generation can be exercised. **Content is hand-written demo material — do not judge generation quality from it.** |
| `faculty@demo-coaching.example` | **DEMO-COA-PHY** | Plan approved, 36 classes from the real BCSE406L syllabus, 1 held, coverage 1.7% from one test lecture. Class 1 has `teaching_pdf`, `notes`, `ppt`. Class 3 is the 84/60 pacing bad case. |

Verified class workspace URLs (IDs are stable in the current database):
- `http://localhost:5173/teach/classes/9e860bb3-7b14-46a9-865f-8b5e84df3e78` (DEMO-COL-DBMS class 1)
- `http://localhost:5173/teach/classes/7cf1d803-989d-4278-afa9-9a7f861c2920` (DEMO-COA-PHY class 1)

**Preservation requirement:** the database contents listed in §8 must survive. `scripts/seed_teaching_demo.py` is idempotent and safe to re-run; it makes no model calls.

---

## 11. Pending tasks and roadmap, in priority order

### 0. **IMMEDIATE — wait for and act on the user's test feedback**
The stack was started for the user with the words *"turn it on will chek and tell you changes."* **At the moment this document was written, their feedback had not yet arrived.** It is the highest-priority input: it may redirect everything below. **Do not start new implementation before reading it.**

Three specific things were put to them:
1. Judge the Class 1 deck **as a projector slide**, not as a document.
2. Generate DEMO-COA-PHY classes 2–5 and judge consistency across topic counts.
3. Say whether class 3's **84-minutes-in-a-60-minute-class** reads as obviously wrong in the UI.

### 1. Deterministic slide pacing (pending the answer to 3 above)
Normalise the model's minute budgets server-side so a deck's total equals the class duration, and surface over-budget slides. **Reason:** it is the one deck defect that is objectively, measurably wrong, and it is fixable without touching content generation — exactly the model/renderer split the user insisted on.

### 2. Measure syllabus coverage recall, then tune `SYLLABUS_TOP_K`
Only 7 of 93 topics were ever verified. **Reason:** coverage % is the product's headline claim; an unmeasured recall makes the number untrustworthy, and the fix may be a one-line config change.

### 3. End-to-end test on the user's own real course (DSA101)
**Reason:** every verification so far has used seeded courses. A real syllabus the founders own is the first honest test of the whole chain.

### 4. Durable generation
Move material generation (and then lecture processing) out of `BackgroundTasks` into a real queue. **Reason:** a restart currently loses in-flight work; `reclaim_stalled` only bounds the damage.

### 5. Health check and `connect_timeout`
Make `/health` actually touch the database, and set a connect timeout on the engine. **Reason:** a green health check during a database outage is worse than no health check.

### 6. Material versioning on regenerate
**Reason:** a teacher who regenerates and preferred the old deck currently has no way back.

### 7. Diagram / visual generation
Turn the `visual` field and the PDF's DRAW boxes into actual generated diagrams. **Reason:** the biggest remaining gap between "a good deck" and "a deck a teacher is proud to project", but it is a new pipeline, so it comes after the cheap wins.

### 8. Deck quality rubric and automated check
**Reason:** quality is currently assessed by a founder opening a file. It will not scale, and prompt changes can regress silently.

---

## 12. How the next conversation should continue development

1. **Read the user's feedback first.** The immediate next task is whatever they report after testing. Everything in §11 is subordinate to it.

2. **Inspect before editing.** This codebase has been burned repeatedly by assumptions:
   - Enumerate API routes with `app.openapi()["paths"]`, not `app.routes`.
   - Check the git head of **both** repos before trusting any earlier description (the original audit was written against a stale frontend checkout).
   - Read the actual prompt and schema files before claiming how generation behaves.
   - Grep for the constant rather than hardcoding a list — a previous test hardcoded 7 material kinds and went stale when the 8th arrived.

3. **Respect the model/renderer boundary absolutely.** You do not write slide content. The product's own provider chain generates it at request time. Your levers are: prompts (`app/ai/materials/prompts.py`), schemas (`app/schemas/teaching_plan.py`), validation (`generation.py`, `teaching_document.py`), renderers (`ppt_builder.py`, `teaching_pdf.py`) and deterministic arithmetic in the service layer. If you find yourself typing a bullet point that will appear on a slide, stop.

4. **Never touch the data.** No resets, no reseeds over the top, no truncation, no destructive migrations, no deletion of demo accounts, courses or records. If a migration looks destructive, stop and ask.

5. **Implement incrementally.** One concern per change. Declare database constraints for both PostgreSQL and SQLite. Never hold a row lock across an ML call.

6. **Test for real, and in this order:**
   - `pytest` for the planner and teaching-document suites (57 tests between them).
   - Then the live stack: start Docker → container → backend → frontend (§10).
   - Then **generate a material through the UI or API and open the resulting file.** A deck change is not verified until a `.pptx` has been opened and looked at, and a PDF change until the PDF has been read.
   - If Docker Desktop has shut down, restart the container **and** the backend — the pool goes stale.

7. **Report honestly.** State what was tested and what was not. Quote real output for failures. Never claim an end-to-end success that was not actually exercised. If a number is unverified, say which part of it is unverified — as with "7 of 93 topics".

8. **Keep secrets out.** No passwords, API keys or environment secret values in code, reports, logs, commits or messages. Demo credentials are read from `scripts/seed_demo.py` when needed and never written down.

9. **Write a report for substantial work**, in the established style and location (backend repo root, `AUDAXITY_*.md`), and commit with the project's git identity (`pulkittaneja09`). The user has asked for direct pushes to `main` so the co-founder can work.

---

## FIRST MESSAGE FOR THE NEXT CHAT

```
Read D:\startupf\academic-ai-backend\AUDAXITY_COMPLETE_CONTEXT.md in full before doing
anything else. It is the complete handover for Audaxity's Academic Intelligence Platform
and contains the product vision, workflow, architecture, implementation status, decisions,
open problems, constraints, file map, demo environment and prioritised roadmap. Treat it
as the authoritative context — I should not have to explain the product again.

The two repos are D:\startupf\academic-ai-backend and D:\startupf\academic-ai-frontend.
Both are clean and pushed to main (backend d323232, frontend b06d734).

Hard constraints, from that document:
- Extend, never rebuild: auth, lecture recording, syllabus upload, the planner.
- Never reset, reseed over, truncate or delete the database. It holds 25 users,
  6 courses, 3 plans, 107 classes, 9 materials. No destructive migrations.
- You never author slide or lesson content. The product's own model generates it at
  request time. Your levers are prompts, schemas, validation, renderers and
  deterministic server-side arithmetic.
- No secrets in code, reports, logs or commits. The demo password is the DEMO_PASSWORD
  constant in scripts/seed_demo.py — read it there, never write it anywhere.
- Verify for real: run the tests, start the stack, generate a material and open the
  actual .pptx / .pdf. Do not claim success you have not exercised.

Start here: I have been testing the running stack. First ask me what I found, because my
feedback is the immediate next task and it may redirect the roadmap.

If I have nothing to report, begin with roadmap item 1 — deterministic slide pacing.
Generated decks currently budget 53 / 56 / 84 / 60 / 66 minutes against a 60-minute class
(class 3 of DEMO-COA-PHY is the 84/60 case). Make the model's minute budgets normalise
server-side so a deck's total equals the class duration, surface any over-budget slide,
and keep content generation entirely in the model's hands. Inspect
app/ai/materials/prompts.py, app/schemas/teaching_plan.py, app/ai/materials/generation.py
and app/ai/materials/ppt_builder.py before changing anything, then implement
incrementally, run the planner and teaching-document test suites, regenerate a deck on
DEMO-COA-PHY and open the .pptx to confirm the pacing now adds up.
```
