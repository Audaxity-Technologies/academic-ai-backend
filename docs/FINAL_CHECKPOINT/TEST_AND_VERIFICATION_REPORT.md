# Test and verification report

Exact commands and exact results, run on 14 November 2026 against PostgreSQL with the
database at head.

## 1. Backend suite

```powershell
.venv\Scripts\python.exe -m pytest -q
```

**293 passed, 9 skipped, 7 warnings.** Up from 274 passed, 9 skipped on arrival.

The nine skips are opt-in suites, not failures:

| Skipped | Needs |
| --- | --- |
| `test_student_progress_postgres.py`, `test_syllabus_postgres.py`, `test_topic_mastery_postgres.py`, `test_student_experience_postgres.py` | `AUDAXITY_DATABASE_INTEGRATION=1` and a migrated disposable database |
| Tesseract OCR and Docling download suites | External binaries and network downloads |

With the integration flag set, the opt-in PostgreSQL workflows run too:

```powershell
$env:AUDAXITY_DATABASE_INTEGRATION = "1"; .venv\Scripts\python.exe -m pytest -q
```

### Added in this checkpoint

`tests/test_institution_scope.py` — **19 tests**, all passing:

* each role resolving to the right visible scope: owner and academic director
  institution-wide, campus admin held to their campus, department head to their
  department, coordinator to their group and its descendants;
* a member with no assignment seeing nothing;
* a coordinator of a child **not** gaining its parent;
* a revoked assignment granting nothing immediately;
* a campus admin's list and **total** both reporting one campus, not the institution's
  two;
* pagination, a status filter and an explicit campus filter each unable to widen scope;
* the group tree containing only visible nodes;
* a child listing refusing a parent the caller cannot see;
* role assignments not being readable as an institution-wide role map;
* an internal call with no context staying unfiltered;
* a suspended member refused a scoped role.

### Warnings

Seven `StarletteDeprecationWarning` for `HTTP_422_UNPROCESSABLE_ENTITY`, from the
pre-existing institutional service. Cosmetic; no behaviour depends on it.

## 2. Frontend

```powershell
npm run typecheck
```

Passes, no errors.

```powershell
npm run build
```

Passes. `build/server/index.js` 286.90 kB, gzip 58.09 kB.

## 3. Migrations

```powershell
.venv\Scripts\python.exe -m alembic upgrade head
```

Applied `e17b5a3c8d42`, `f28c4e5a9b13`, `g39d5e6b0c24`, `h4ae6f71d835`, `i5bf7a82e946`.
Database and head are both `i5bf7a82e946`. Every pre-existing table's row count is
unchanged; all 8 pre-existing courses have `institution_id IS NULL`. Detail in
[the database report](DATABASE_AND_MIGRATION_REPORT.md).

## 4. PostgreSQL-specific verification

PostgreSQL **was** available and was used.

The corrected membership CHECK was exercised directly, inside a rolled-back transaction:

```
owner          -> ACCEPTED
administrator  -> ACCEPTED
member         -> ACCEPTED
superuser      -> refused (IntegrityError)
institutions left behind: 0
```

This is the one check a SQLite pass could not have established, because the test suite
builds its tables from the ORM metadata rather than from the migrations.

## 5. End-to-end smoke test

With the backend running on port 8000 and the demo seed applied:

```powershell
.venv\Scripts\python.exe -m scripts.smoke_demo --base http://127.0.0.1:8000
```

**29 passed, 0 failed.** Over HTTP, as the real users, against real PostgreSQL:

| Scenario | Checks |
| --- | --- |
| Service is up | Health endpoint |
| A — Institution setup | Owner signs in, lists institutions, reads campuses and groups |
| D — Institutional visibility | Overview responds; structure counted; teaching and mastery separate; mastery withheld honestly with no evidence; cohort floor stated; the seeded course is attached to a group |
| B — Teacher | Signs in, lists courses, sees their own demo course |
| C — Student | Signs in, sees their enrolled course, dashboard responds reporting absence rather than a fabricated score |
| E — Isolation | Cross-tenant owner refused; cross-tenant overview refused; plain member refused the roll; unscoped member's campus list empty; anonymous refused |
| F — Failures | Unknown institution refused cleanly; malformed institution header rejected |

## 6. Browser verification

The frontend was started with `npm run dev` and driven in a real browser.

* `student1@demo-school.example` signed in through the login form.
* The student dashboard rendered at `/workspace` with honest empty states throughout —
  "Nothing measured yet … which is not the same as a score of zero", "Only topics you
  have actually answered questions on can appear here". **No fabricated numbers.**
* `/workspace/courses` listed exactly the enrolled course, `DEMO-SCH-MATH`.

## 7. Seed idempotency

```powershell
.venv\Scripts\python.exe -m scripts.seed_demo
```

Run twice. The second run produced identical counts: 3 institutions, 21 memberships, 3
campuses, 1 department, 3 academic years, 2 terms, 5 groups. It also repaired 21 demo
accounts whose original `.test` domain the API's own email validation refuses, so the
accounts it creates can actually sign in.

## 8. What was not verified

* **Lecture upload, transcription, note generation and syllabus alignment were not run
  end to end in this checkpoint.** They are pre-existing, unmodified, covered by their
  own tests, and the live database holds 10 lectures, 10 notes and 259 syllabus mappings
  from earlier real runs. But the teacher workflow from audio to approved notes was not
  re-executed here, and it needs AI provider credentials to run at all.
* **Concurrency** on the single-current-academic-year rule.
* **RAG isolation across two institutions** holding similar content.
* **Scale.** Every number here comes from a database of tens of rows.
