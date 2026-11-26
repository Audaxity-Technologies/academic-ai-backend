# Audaxity: Class-wise Teaching Content Generation

**Date:** 25 November 2026
**Built on:** the existing dashboard, auth, syllabus upload, teaching planner and lecture
recording. None of them was rebuilt.

---

## 0. First, what already existed

The brief says the system "does NOT generate the actual educational content". That is not
quite right, and the difference decided what I built.

Class-wise content generation already existed from the previous session, with **seven**
material kinds — `notes`, `ppt`, `examples`, `practice`, `activities`, `recap`,
`assignment` — each grounded in the specific syllabus topics allocated to one class, each
validated against a schema, with status tracking, retry and provenance. The `.pptx` was
already a real downloadable file (verified at 56,623 bytes, 10 slides, speaker notes on
all of them).

What was genuinely missing is what your brief centres on, and it is the important part:

1. **No teaching PDF at all.** No material kind rendered to PDF, so there was nothing a
   teacher could print and teach a whole class from. This was the real gap.
2. **The existing `notes` schema was a teaching *aide*, not a lesson.** Title, overview,
   sections with key points, misconceptions, summary. Nothing like prerequisites, a timed
   sequence, per-topic terminology and mechanism, worked examples with code and output,
   classroom interaction, assessment with an answer key, or a next-class preview.
3. **Single-shot generation only.** Every kind was one model call, so a long document
   would have been truncated rather than split.
4. **No completeness check** that every allocated topic was actually covered.
5. **No capacity flag** when a class holds more topics than its minutes allow.

So this work adds a new kind, `teaching_pdf`, with a much deeper schema, multi-pass
generation, completeness validation and a PDF renderer — and leaves the existing seven
untouched.

---

## 1. Architecture implemented

```
Confirmed syllabus (units, topics, official hours)
        │
Approved teaching plan ── planned class ── allocated topics (+ subtopics, minute budgets)
        │
Class Context Builder          app/services/class_material_service.py
  · section A built from the DATABASE, never asked of the model
  · per-topic briefs carrying the planner's own minute budget
  · previous and next class, unit titles, syllabus version, academic level
        │
Multi-pass generator           app/ai/materials/teaching_document.py
  · one model call PER ALLOCATED TOPIC  → TopicExplanation
  · one model call for the framework    → TeachingFramework
        │
Validation
  · every allocated topic present, matched by normalised title
  · a renamed topic is corrected back to the allocated title
  · an explanation under 400 characters of body is refused as a summary
  · any failed topic aborts the whole document — no partial lesson is stored
  · capacity computed in arithmetic, not asked of the model
        │
TeachingDocument (validated)   app/schemas/class_material.py
        │
        ├── render_teaching_pdf()   app/ai/export/teaching_pdf.py   → .pdf
        └── build_deck()            app/ai/materials/ppt_builder.py → .pptx  (existing)
        │
outputs/class_materials/<material_id>.{pdf,pptx}
        │
GET /api/v1/teaching/materials/{id}/download   (authorised, path-contained)
```

**Why multi-pass.** A class with four topics, each needing fundamentals, terminology,
mechanism, worked examples with code, misconceptions and applications, does not fit in one
model response. Asked anyway, a model exhausts its output budget and stops mid-sentence —
and if the JSON happens to close, it still *validates*. A truncated lesson is worse than a
refused one, because the teacher discovers it in front of a class. Splitting also means one
weak topic is retried on its own rather than regenerating the whole document.

**Content is separated from rendering,** as the brief asks: the validated
`TeachingDocument` is stored as JSON in `class_materials.content`, and the PDF is a pure
function of it. The same content could be exported to another format without regeneration.

---

## 2. Files changed

### New (3)
| File | Purpose |
|---|---|
| `app/ai/materials/teaching_document.py` | Multi-pass generation, completeness validation, capacity arithmetic |
| `app/ai/export/teaching_pdf.py` | The reportlab renderer for the teaching document |
| `alembic/versions/n0a1b2c3d4e5_add_teaching_pdf_material_kind.py` | Widens the `kind` CHECK constraint |
| `tests/test_teaching_document.py` | 13 tests for generation, validation and rendering |

### Modified (7)
| File | Change |
|---|---|
| `app/schemas/class_material.py` | `TeachingDocument` and its 12 supporting models (sections A–H); `teaching_pdf` added to `MaterialKind`; deliberately **absent** from `MATERIAL_SCHEMAS`, since it is assembled rather than validated from one response |
| `app/ai/materials/prompts.py` | `TOPIC_PROMPT` and `FRAMEWORK_PROMPT` |
| `app/models/teaching_plan.py` | `teaching_pdf` first in `MATERIAL_KINDS` |
| `app/services/class_material_service.py` | `_build_teaching_document()` context builder; `teaching_pdf` branch that renders the PDF |
| `app/api/v1/teaching.py` | `MEDIA_TYPES` by file extension instead of a hardcoded pptx type |
| `app/lib/api/teaching.ts` *(frontend)* | New kind, label, hint, `MATERIAL_FILE_EXTENSION` |
| `app/components/workspace/class-materials.tsx` *(frontend)* | Teaching-PDF preview renderer; download button uses the right extension per kind |

---

## 3. The AI generation pipeline

**Per topic** (`TOPIC_PROMPT`, one call each): fundamentals that build from what a student
knows, terminology defined precisely, **how and why it works** (explicitly called out as
the part that separates teaching from summarising), step-by-step where the topic is a
procedure, a diagram or table described in words for the teacher to draw, worked examples
with code and output for technical topics, the misconceptions students actually hold, and
real-world use. Each call is told the topic's own minute budget from the planner, so depth
matches the time the schedule gives it.

**Framework** (`FRAMEWORK_PROMPT`, one call): prerequisites and recap, a timed sequence
that must sum to the class duration, classroom questions and prompts, activities, likely
doubts with answers, assessment (conceptual, application, MCQs with four options, all with
answers) plus homework, and the summary with a next-class preview.

Both prompts carry the shared grounding block already used by the other kinds: course,
unit, the exact allocated topics, objectives, duration, academic level — plus the standing
rules that it must teach only the allocated topics, must not invent facts it is unsure of,
and must make illustrative examples read as examples rather than syllabus content.

**Rules enforced in code, not left to the prompt:**

| Brief's rule | How it is enforced |
|---|---|
| Teach only the allocated topics | One call per allocated topic; the framework gets only those titles |
| Do not skip an allocated topic | Completeness check on normalised titles; missing → whole document refused |
| Do not invent topics | The model is given the title and its answer is matched; a rename is corrected back |
| No future-class topics | The next class is passed as context for a *preview* only |
| No repeated previous content | Previous class passed for a recap only |
| Real explanations, not summaries | Body under 400 characters → refused as too short to teach from |
| Flag an over-full class | `capacity_note()`, deterministic arithmetic from the planner's budgets |

## 4. PDF and PPT generation

**PDF** (`app/ai/export/teaching_pdf.py`, reportlab platypus, A4): all eight sections in
order — class information table built from the database, prerequisites and recap, the timed
sequence as a table, teaching content one section per topic, classroom interaction,
assessment, **answer key on its own page** so the questions can be printed without it, and
the class summary. A capacity warning renders in an amber block at the top. A provenance
note records how many model calls produced it and asks the teacher to review before
teaching.

Text is escaped through the existing `escape_note_text` before it reaches reportlab,
because a `Paragraph` parses its input as mini-HTML — generated content containing `5 < 6`
or `Student<T>` would otherwise raise or silently drop. There is a test for exactly that.

**PPT** is the existing `ppt_builder.py`, unchanged: 16:9, Audaxity navy, at most six
bullets a slide, speaker notes carrying the detail. The two are separate actions on the
same class and draw on the same allocated topics, as the brief requires.

## 5. Storage

One row per `(planned_class_id, kind)`, enforced by a unique constraint, so regenerating
**replaces** rather than accumulating — "the PDF for class 4" is never ambiguous. The file
lives at `outputs/class_materials/<material_id>.pdf`, and because the name is the row id,
a regeneration overwrites in place and no orphans build up. Downloads resolve through
`resolved_file()`, which checks the stored path is inside that one directory before opening
it, so a bad row cannot read anything else.

Each row carries `status`, `error`, `attempt`, `model`, `provider`, `prompt_version` and
`generated_at`. The attempt token means two concurrent generations cannot overwrite each
other: only the run still holding the token may publish.

Materials are tied to the class, and through it to the plan and the plan's
`syllabus_document_id`, so a document is always attributable to a syllabus version.

---

## 6. Test results

### The example class tested

**`DEMO-COA-PHY` (Demo Competitive Academy), Class 1 of 36, "Intro to Relational DB & SQL"**,
from the confirmed syllabus **BCSE406L NoSQL Databases v4**, 60 minutes, three allocated
topics. Driven over HTTP as `faculty@demo-coaching.example`.

| Check | Result |
|---|---|
| Generate | **202** accepted, **ready after 20 s** |
| Model calls | **4** — three topics plus the framework |
| Topics explained | **3 of 3** allocated |
| Depth per topic | fundamentals 588–980 chars, mechanism 866–1,513 chars, 5–8 terms, 1–2 worked examples, 3–5 misconceptions, 1–2 real-world uses each |
| Timing | sums to **exactly 60 minutes** across 9 blocks |
| Class info | course, unit, "Class 1 of 36", date 2026-11-30, 60 minutes, level, **syllabus v4** — all from the database |
| Capacity warning | **fired correctly**: "The 3 topics … need about 75 minutes … but the class is 60 minutes" |
| Assessment | conceptual, application, 2 MCQs, homework, all with answers |
| **Download** | **HTTP 200, 27,940 bytes**, `content-type: application/pdf`, `filename="class-1-teaching_pdf.pdf"` |
| **PDF verified** | magic `%PDF-`, reopened in PyMuPDF: **11 pages, 24,007 characters** |
| **All 20 sections present** | Teaching material, Before this class, Students should already know, Suggested teaching sequence, Teaching content, Starting point, Terminology, How and why it works, Common misconceptions, Where this is used, In the classroom, Questions to put to the class, End-of-class assessment, Multiple choice, Homework, Answer key, Class summary, Key takeaways, Next class, Capacity |
| All three topics in the body | ✓ Relational Database Revolution, ✓ Design Limitations, ✓ Impedance Mismatch |

### Regeneration and guards

| Check | Result |
|---|---|
| Regenerate | 202 → ready in 30 s; **same row id reused, exactly 1 row** for the class and kind |
| Concurrent generation | first **202**, second **409** "already being generated" |
| Class with no allocated topics | **failed** with "This class has no syllabus topics allocated… Allocate topics on the teaching plan first." No file, no content stored |
| PDF and PPT side by side | both `ready`; PDF 28,247 bytes `application/pdf`, PPTX 56,623 bytes `…presentationml.presentation`; magic bytes `%PDF-` and `PK\x03\x04` |
| Frontend class route | `/teach/classes/{id}` → **200** |

### Automated tests

- **`tests/test_teaching_document.py`: 13 passed.** Capacity arithmetic (over budget, within
  budget, too many topics to teach); a document missing an allocated topic refused; a failed
  topic aborting rather than publishing a gap; an empty class refused; a too-short
  explanation refused; a renamed topic corrected back; every allocated topic reaching the
  assembled document with the right call count; the PDF being a real PDF with every section;
  the capacity warning appearing in the PDF; `5 < 6`, `Student<T>` and `List<Student>`
  surviving rendering; a sparse document still rendering.
- **Full backend suite against real PostgreSQL 18.7 + pgvector: 470 passed, 1 failed, 4 skipped.** The single failure is the pre-existing `test_lecture_voice.py::test_a_language_the_model_cannot_speak_is_refused`, which needs `soundfile` from the optional `voice` extra and is unrelated to this work. The 4 skips are environmental (Tesseract data, an opt-in Docling model download, a test-isolation stub).
- **Frontend typecheck exit 0; build succeeded.**

### Migration

`n0a1b2c3d4e5` applied: one CHECK constraint replaced to allow `teaching_pdf`. No table or
column added or dropped, no row read or rewritten. Single head. The constraint now lists all
eight kinds. The downgrade deletes `teaching_pdf` rows first, because a narrower CHECK
cannot be applied while they exist — they are regenerable material, not a record of
anything a person did.

## 7. Existing functionality still works

Verified after the change: syllabus upload → parse → confirm, plan propose → approve,
`notes` and `ppt` generation, PPT download, the lecture recording pipeline with
`planned_class_id` linking, and the planned-versus-taught comparison.

Adding the eighth kind broke exactly one test — `test_the_class_workspace_lists_every_material_kind`,
which hardcoded the seven kinds it was written against. It now derives the expected set
from `MATERIAL_KINDS`, so the next addition cannot make it stale in the same way. That was
a stale assertion, not a regression in behaviour.

---

## 8. Remaining limitations

1. **Generation is still synchronous inside a background task in the web process.** It
   returns 202 immediately and the frontend polls, which is the right contract, but the work
   runs in FastAPI's `BackgroundTasks`. A restart mid-generation leaves the row `generating`
   until `reclaim_stalled` turns it into a retryable failure after 15 minutes. A durable
   queue with a separate worker remains the real fix, and remains unbuilt.
2. **Cost scales with topics.** One model call per allocated topic plus one: a 3-topic class
   is 4 calls. A 15-topic revision class is 16. There is no per-course quota.
3. **No image generation.** Diagrams are *described in words* for the teacher to draw. This
   is deliberate — a wrong generated diagram on a projector is worse than a clear
   instruction — but it is not what some teachers will expect.
4. **Teaching quality is unjudged.** The document is well-formed, on-syllabus, complete and
   appropriately long. Whether its explanations are *good* needs a subject teacher to read
   one. The schema guarantees shape, never correctness, and the model can still be
   confidently wrong inside a well-formed section.
5. **Older versions are not preserved.** Regenerating replaces the row and overwrites the
   file. The brief asks to "preserve the older version where appropriate"; the unique
   constraint currently makes one current material per kind. Versioning would need a
   `superseded` flag and distinct filenames.
6. **The PPT is not regenerated when the PDF is.** They are independent actions, so a
   teacher who edits class topics must regenerate both. Nothing warns them that one is now
   older than the class it belongs to.
7. **No cross-check between PDF and PPT.** The brief asks that they be consistent; both are
   grounded in the same allocated topics, but nothing compares the two outputs.
8. **MCQ option count is not enforced at four.** The prompt asks for four; the schema allows
   two to six, so a three-option question would pass.
9. **`DEMO-COA-PHY` is "Demo Physics" carrying a NoSQL syllabus**, because that is the only
   sample PDF in the repo. The generated document is correct for the syllabus it was given;
   the course name mismatch is my test fixture, not a product fault.
10. **Test residue in the demo data**, left rather than deleted: generated materials on
    Class 1, a draft plan v2, several syllabus versions. All are normal product states.

---

## 9. How a teacher uses it

1. Open a course under `/teach`.
2. **Syllabus** tab → upload the official syllabus → Extract → review → Confirm.
3. **Teaching plan** tab → Generate → read the assumptions → Approve.
4. **Classes** tab → open any class.
5. **Teaching materials** → **Generate Teaching PDF** and **Generate PPT**.
6. Review in place, or **Download .pdf** and **Download .pptx**.
7. Teach, and record the lecture with the existing recorder on the same page.

No prompt writing, no manual topic entry: the context comes from the confirmed syllabus and
the approved plan.
