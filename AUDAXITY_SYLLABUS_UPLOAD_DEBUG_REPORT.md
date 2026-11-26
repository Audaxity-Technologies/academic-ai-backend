# Audaxity: Syllabus Upload Debug Report

**Date:** 25 November 2026
**Reported symptom:** teacher dashboard shows "Failed to connect" when uploading a syllabus.
**Verdict:** upload was never broken. Two later steps hung, and the browser reported the hang as a connection failure.

---

## 1. Exact cause of the failure

**Upload itself worked throughout.** `POST /api/v1/courses/{id}/syllabus/upload` returned
**201 in 0.09 s**, with correct CORS headers and a database row written. Three of those
rows already existed from your own attempts before I touched anything.

The failures were in the two steps **after** upload, and both have the same shape: a
machine-learning job runs inside a synchronous HTTP request, with no timeout and no
warm-up, so the client always gives up first while the server carries on.

| # | Step | What hung | Measured |
|---|---|---|---|
| **A** | **Extract topics** (`POST /syllabus/{id}/parse`) | Docling's PDF layout model — a vision model on a CPU-only host, downloading its weights on first use | **ran >12 minutes without finishing**; native PyMuPDF extraction of the same file: **0.89 s** |
| **B** | **Confirm syllabus** (`POST /syllabus/{id}/confirm`) | `bge-small` embedding model load, **while holding a `SELECT … FOR UPDATE` lock on the course row** | model load **16.7 s** warm, minutes cold; encoding 93 topics **0.1 s** |

Because the UI's "Extract topics" button sits immediately after upload, a hang in (A)
reads to a teacher as "the upload failed".

**(B) was the more serious defect.** `confirm()` took a row lock on the course, then did
the embedding work, then committed. An HTTP client giving up does not cancel the server
thread, so one slow confirm left a transaction open holding that lock — and **every later
confirm on that course blocked behind it indefinitely**, until the process was restarted.

A third, separate bug was found while testing error handling: a **corrupt PDF returned
HTTP 500 instead of 422** (§7).

---

## 2. Evidence

**Upload worked, parse never returned.** The four syllabus rows for `DEMO-COA-PHY`, and
`scripts/seed_demo.py` creates none — so all four are real upload attempts:

```
 version | parsing_status | created_at (UTC)
       1 | extracting     | 16:27:04     <- yours, parse started, never finished
       2 | pending        | 16:34:19     <- yours, uploaded only
       3 | extracting     | 16:37:33     <- yours, parse started, never finished
       4 | pending        | 16:44:02     <- mine, HTTP 201 in 0.09s
```

**The server log proves where it stopped.** 590 requests logged, including:
- `OPTIONS …/syllabus/upload` → **200** (CORS preflight fine)
- `POST …/syllabus/upload` → **201**
- `OPTIONS …/syllabus/{id}/parse` → **2 preflights** (the browser tried twice)
- `POST …/syllabus/{id}/parse` → **0 completed responses**. uvicorn logs a request only
  when it finishes, so both parse requests never returned.
- The 1.2-second status polls (`GET /syllabus/{id}`) all returned **200**, which rules
  out a dead backend, a bad base URL, a CORS problem and a slow database.

**CORS was never the problem** — the preflight from the browser's real origin:

```
access-control-allow-origin: http://localhost:5173
access-control-allow-credentials: true
access-control-allow-headers: authorization
access-control-allow-methods: DELETE, GET, HEAD, OPTIONS, PATCH, POST, PUT
```

**The lock cascade, caught live in `pg_stat_activity`:**

```
pid  | state               | wait_event    | running_for | query
4897 | idle in transaction | ClientRead    | 00:20:54    | INSERT INTO syllabus_units …
6172 | active              | transactionid | 00:10:18    | SELECT courses.id … FOR UPDATE
```

PID 4897 is the abandoned first confirm, still holding the course lock 21 minutes later.
PID 6172 is the retry, blocked on it. After the fix: **0 ungranted locks.**

**Model timings, measured in isolation:**

```
native PyMuPDF extraction : 0.89 s   (2 pages, 5,208 chars)
Docling PDF extraction    : >12 min, did not finish
embedding model load      : 16.7 s
embedding 93 topics       : 0.1 s
torch                     : 2.14.1+cpu, cuda.is_available() = False
```

### Classification

Not connection-refused, not CORS, not 401/403, not 404/405/413/415/422, not a 500 at the
upload step. **A server-side hang in post-upload ML work, surfaced to the browser as a
network error.** Plus one genuine 500 on corrupt input, fixed in §4.

---

## 3. Files changed

| File | Change |
|---|---|
| `app/core/config.py` | New `SYLLABUS_PDF_EXTRACTION: Literal["native","docling"] = "native"` |
| `app/services/syllabus_document_service.py` | Pass `native_pdf` into the parser; **restructured `confirm()` so embeddings are computed before any lock**; new pure `embedding_inputs()` helper; new `checked_hierarchy()` |
| `app/rag/embeddings.py` | Thread-safe single load; new `warm_embedding_model()` |
| `app/main.py` | Lifespan hook warming the embedding model in a daemon thread; `AUDAXITY_SKIP_MODEL_WARMUP=1` escape hatch |
| `app/api/v1/syllabus/router.py` | New `discard_upload()` so cleanup cannot mask a 422 with a 500 |
| `app/services/class_coverage_service.py` | Singular/plural fix in the delivery message |

No database migration. No frontend change was needed — the frontend was not at fault.

---

## 4. Fixes implemented

**1. PDF extraction defaults to native (the "Failed to connect" fix).**
`SYLLABUS_PDF_EXTRACTION=native` uses PyMuPDF — 0.89 s versus Docling's >12 minutes. It is
already the parser's own fallback path, so the output shape and its "review table layout"
warning are well-trodden. Set `docling` only offline/batch or on a GPU host. **DOCX is
unaffected** and still uses Docling, whose DOCX path is an XML read, not vision inference
(verified: 13.4 s end to end).

The choice is made *before* work starts, deliberately: `_docling()` holds a module-level
`DOCLING_LOCK` for the whole conversion, so bounding it with a thread timeout would leak
that lock and block every later parse in the process.

**2. Embeddings moved outside the course lock (the frozen-course fix).**
`confirm()` now validates the draft, computes embeddings, and only then takes
`FOR UPDATE` and writes. Embedding inputs depend solely on the stored hierarchy, never on
database state, so they are safe to compute first. The hierarchy is fingerprinted before
and after locking: if the draft was edited in between, the caller is told to confirm again
rather than being given mismatched vectors.

**3. Embedding model warmed at startup.**
A daemon thread loads it during boot, so no teacher pays the 16.7 s (or cold-download)
cost inside a click. Boot is not delayed — health answered **4 s** after start, with the
model loading behind it. A confirm arriving mid-warm-up waits on the same load lock rather
than starting a second load.

**4. Corrupt PDF now returns 422, not 500.**
PyMuPDF leaves a file handle open when it fails to open a corrupt PDF; on Windows the
cleanup `path.unlink()` then raised `PermissionError: [WinError 32]` from inside the
`except ValueError` handler, replacing a clean 422 with a 500 and a stack trace. Cleanup
failure is now logged and swallowed.

---

## 5. Configuration changes

| Setting | Value | Why |
|---|---|---|
| `SYLLABUS_PDF_EXTRACTION` | `native` (new default) | §4.1 |
| `AUDAXITY_SKIP_MODEL_WARMUP` | unset; `1` skips warm-up | For the test suite and import-only tooling |
| `DATABASE_URL` host | `127.0.0.1`, **not** `localhost` | Pre-existing, fixed earlier today: `localhost` resolves to `::1` as well as `127.0.0.1`, Docker publishes IPv4 only, and libpq has no connect timeout — so every connection waited ~130 s before falling back. `127.0.0.1` connects in 0.04 s |

`SYLLABUS_TOP_K` was left at `10`. See §14.

## 6. Database changes

**None.** No migration, no schema change, no data deleted. Two abandoned transactions
from my own failed tests were terminated with `pg_terminate_backend`, which rolled them
back; the document was left exactly as before (`units=0, topics=0` — nothing partial).

All seeded demo accounts, courses, institutions and student records are intact.

---

## 7. Upload test results

All via HTTP against the running stack as `faculty@demo-coaching.example`.

| Case | Before | After | Response |
|---|---|---|---|
| Valid PDF | 201 | **201** | version created |
| Valid DOCX | 201 | **201** | version created |
| Corrupt PDF | **500** | **422** | "The PDF is unreadable or corrupt" |
| Unsupported type (`.png`) | 422 | **422** | "Choose a PDF, DOCX, or TXT file…" |
| Oversized (51 MiB) | 413 | **413** | "Syllabus files must be at most 50 MiB." |
| Missing file field | 422 | **422** | Pydantic `field required` |
| No auth token | 401 | **401** | "Not authenticated" |
| Another teacher's course | 403 | **403** | "You do not have access to this course" |

`.txt` is accepted by design — it is in the parser's `FORMATS`.

## 8. Syllabus extraction results

Real file: `sample_syllabus.pdf` (a VIT course sheet), **parse 200 in 10.5 s**.

- Subject **NoSQL Databases**, code **BCSE406L**
- **8 units, 93 topics**, 2 pages processed
- **Official teaching hours extracted per unit**: 5, 4, 6, 7, 6, 7, … → the planner used
  stated hours, not estimates
- `needs_review: true`, with honest warnings: "Used native PDF text extraction. Review
  table layout and reading order." and "Adjusted unverified page references for 4 entries"
- **Confirm: 200**, version active, **8 units and 93 topics persisted with embeddings**
- DOCX: parse 200 in 13.4 s, 1 unit, 3 topics, warned "Word documents have no fixed
  physical page references."

## 9. Teaching plan results

`POST /teaching/courses/{id}/plan/propose` → **201 in 11.95 s**.

- **36 sessions**: 32 lecture, 2 revision, 2 assessment
- **All 93 topics allocated** (validation rejects a plan that drops or invents one)
- `source: ai`, `official_hours_topics: 93`, `estimated_hours_topics: 0`,
  `total_minutes: 2700`, `calendar_capacity: 48`
- Assumption shown to the teacher: *"Every duration here comes from the hours printed in
  the syllabus."* — official hours are never silently presented as estimates, or vice versa
- Dates respect the cadence and skip the holidays passed (25 Dec, 1 Jan, 26 Jan)
- Sensible titles in syllabus order: "Intro to Relational DB & SQL", "Key-Value
  Foundations", "Document DB Intro & MongoDB", ending with revision and assessment
- The model flagged, honestly: *"Topic 93 is a 120-minute industry guest session; it may
  need to be split into two 60-minute slots."*
- **Approve → 200**, status `approved`
- **Re-proposal does not duplicate classes**: v1 (approved) kept its 36 classes, v2 became
  a separate draft (66 classes, deterministic allocator), and the course still answers with
  the approved v1

## 10. PPT generation and download

- Generate → **202**, ready after **20 s**
- 10 slides: title, objectives, 4 content, worked example, check-understanding, summary
- Provenance recorded: `provider=groq`, `model=openai/gpt-oss-120b`,
  `prompt_version=materials-1`
- **Download → 200, 56,623 bytes**,
  `content-type: application/vnd.openxmlformats-officedocument.presentationml.presentation`,
  `content-disposition: attachment; filename="class-1-ppt.pptx"`
- Verified as a real file, not a preview: magic bytes `PK`, re-opened in `python-pptx`,
  **10 slides at 13.33×7.5 in (16:9)**, **speaker notes on 10/10 slides**, font sizes
  44/34/22/19/14/12/11 pt
- Teaching notes also generated (ready in 20 s)

## 11. Lecture recording integration

The existing pipeline was reused unchanged; nothing was rebuilt.

A **test transcript I wrote** (1,828 chars, clearly labelled) was submitted through the
existing `POST /lectures/transcript` path with `planned_class_id` set. It deliberately
covered two of Class 1's three topics and omitted the third.

- **200 in 50.9 s**; notes generated ("Relational Databases and Their Limitations",
  2 sections); PDF produced
- **Lecture linked to the planned class** (`planned_class_id` returned)
- Background syllabus alignment **completed in 5 s**, 93 mapping rows stored
- Planned-vs-taught comparison:

| Planned topic | Verdict | Evidence |
|---|---|---|
| The Relational Database Revolution with SQL | **covered** (0.98) | verbatim quote from the transcript |
| Design Limitations | not_covered (0.00) | none — **false negative, see §14** |
| Impedance Mismatch | not_covered | none — correct, deliberately omitted |

Also reported: 1 topic taught outside the plan ("Motivations for NoSQL Databases",
partially covered). A topic merely *mentioned* is **not** credited as taught.

**Not tested:** live microphone recording and Whisper speech-to-text. That needs real
classroom audio, which does not exist here; fabricating audio would not prove anything.

## 12. Demo account regression

| Account | Login | Role | Courses | Teaching dashboard | Notes |
|---|---|---|---|---|---|
| `faculty@demo-coaching.example` | 200 | teacher | 1 | 200 | Full workflow exercised above |
| `aspirant1@demo-coaching.example` | 200 | student | 1 | **403 correctly refused** | dashboard/profile/notes/notifications all 200 |
| `director@demo-coaching.example` | 200 | teacher | 0 | 200 (empty) | delivery, concerns, academics overview/people all 200 |
| `principal@demo-school.example` | 200 | teacher | 0 | 200 (empty) | own institution only |
| `registrar@demo-college.example` | 200 | teacher | 0 | 200 (empty) | own institution only |

**Data isolation verified:**
- Coaching director → Demo Public School: **403**; → Demo State College: **403**
- Principal, registrar and the student → faculty's teaching plan: **403** each

**Concern workflow verified end to end:** director raised a concern → **201**; faculty
**received** it (reason `behind_syllabus`, with the finding text); faculty acknowledged it
→ 200 and `acknowledged_at` recorded in the database; a same-day duplicate created **no
second row** (the daily unique constraint held).

Three things that looked like bugs and were not: the director's own concern list is empty
because that endpoint is `my_concerns` — concerns about courses *you teach*; the
acknowledge response omits `acknowledged_at` from the body though it is stored; and the
duplicate POST returns 201 rather than 409 while correctly writing nothing.

Nobody was forced into the teacher workflow — director, principal and registrar simply
see an empty teaching dashboard because they own no courses.

## 13. Tests executed

| Check | Result |
|---|---|
| Backend suite vs **real PostgreSQL 18.7 + pgvector 0.8.7** | **457 passed, 1 failed, 4 skipped** — identical to before these changes, so no regressions |
| The 1 failure | `test_lecture_voice.py::test_a_language_the_model_cannot_speak_is_refused` — **pre-existing**, needs `soundfile` from the optional `voice` extra |
| The 4 skips | Environmental: Tesseract language data (2), opt-in Docling model download (1), test-isolation stub (1) |
| Frontend typecheck | **exit 0**, no errors |
| Frontend build | **succeeded** |
| Migrations | single head `m9f0a1b62384`; no new migration |
| API/auth/authorization | 8 upload cases + 14 cross-account probes above |
| Lecture recording regression | transcript pipeline, notes, linking, alignment, coverage — all exercised |

The suite also dropped from 310 s to **56 s**, a side effect of the `127.0.0.1` database fix.

---

## 14. What remains broken or incomplete

1. **Syllabus coverage recall is poor on a large syllabus.** Only **7 of 93 topics were
   verified** for the test lecture. Each transcript window shortlists `SYLLABUS_TOP_K=10`
   candidates by embedding similarity, so against 93 competing topics a generic title like
   "Design Limitations" never reached the verifier and defaulted to `not_covered` — even
   though the lecture plainly taught it. The engine is precision-biased, which is the right
   bias, but this is a **false negative a teacher would notice**. I did **not** change the
   default, because raising it multiplies LLM cost per lecture: that is your call. The repo
   already has the harness to decide it properly (`app/ai/syllabus/evaluation/`).
2. **Parsing and confirming are still synchronous.** They now finish in ~10 s and ~1 s, but
   a larger syllabus will push back toward the client timeout. The frontend already polls
   `parsing_status` every 1.2 s, so the clean fix is a 202-plus-poll contract and a real
   worker. Unchanged here, and the same gap the audit raised for lecture processing.
3. **Docling mode is effectively unusable on CPU** (>12 min, unbounded). It remains
   available behind the setting but should not be used behind a request on this hardware.
4. **No connect timeout on the database engine.** `app/database/database.py` sets
   `pool_pre_ping` but no `connect_timeout`, so an unreachable database makes requests hang
   rather than fail fast. `/api/v1/health/` stays green throughout, because it never touches
   the database — a monitor watching it would report everything fine while every real
   request hung.
5. **Live Whisper transcription unverified** (no real audio here).
6. **Generated teaching quality unjudged.** The deck and notes are well-formed and
   on-syllabus; whether they are good enough to teach from needs a teacher's eyes.
7. **Test residue left in the demo data**, deliberately rather than deleted: a draft plan
   v2 on `DEMO-COA-PHY`, several syllabus versions, one test lecture with a draft note, and
   one acknowledged concern. All are normal product states. The note is a draft, so students
   correctly see nothing.
8. **`DEMO-COA-PHY` is "Demo Physics" but now carries a NoSQL Databases syllabus**, because
   that is the only sample PDF in the repo. The deck title reads "Demo Physics — Intro to
   Relational DB & SQL". The product is behaving correctly; the mismatch is my test data.
9. The seeded faculty account owns **one** course, not two as the brief assumed.

---

## 15. Commands to run the application

```powershell
docker compose -f docker-compose.dev.yml up -d
```

```powershell
cd D:\startupf\academic-ai-backend; .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

```powershell
cd D:\startupf\academic-ai-frontend; npm run dev
```

Then open **http://localhost:5173**, sign in as `faculty@demo-coaching.example` with the
password in [`scripts/seed_demo.py`](scripts/seed_demo.py) (the `DEMO_PASSWORD` constant,
which the seeder also prints), and go to **`/teach`**.

The full path, all of it verified above: open **DEMO-COA-PHY** → **Syllabus** tab → upload
`sample_syllabus.pdf` → Extract topics → review → Confirm → **Teaching plan** tab →
Generate → read the assumptions → Approve → open **Class 1** → generate Teaching notes and
Presentation → Download .pptx → Record or upload a lecture → **Planned against taught**.

Useful checks:

```powershell
docker exec audaxity-pg psql -U audaxity -d audaxity -c "select version, parsing_status, is_active from syllabus_documents order by version"
```

```powershell
cd D:\startupf\academic-ai-backend; $env:AUDAXITY_DATABASE_INTEGRATION='1'; .\.venv\Scripts\python.exe -m pytest -q tests
```
