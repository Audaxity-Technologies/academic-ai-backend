# Final architecture

What Minutes actually is on 14 November 2026, as built — not as planned.

## 1. Shape

```
FastAPI (app/) ── PostgreSQL + pgvector ── React Router SPA (audaxity_frontend/)
                            │
                  Gemini / Groq / Ollama / Whisper
```

One backend, one database, one frontend. No Docker, Redis or Celery: the application does
not use them and none was added for appearance.

## 2. The three layers, and which owns what

**The academic engine** is the execution layer and the oldest part. Courses, enrolment,
lectures, transcription, notes and their approval, syllabus documents with versioning,
lecture-to-syllabus alignment with transcript evidence, coverage, RAG retrieval, the AI
tutor, practice exams, question-to-topic mappings, student mastery. Nothing in later work
replaced any of it.

**The student experience** sits on top of the engine. Academic contexts, the student
application shell, the home dashboard, the notes library, bookmarks, preferences,
notifications, the exam preparation studio and flashcards with decks and spaced
repetition. It reads the engine; it never reimplements it.

**The institutional layer** sits above both. Institutions, settings, memberships,
campuses, departments, academic years, terms, groups and scoped role assignments.

## 3. Where the layers meet

Exactly one join, and it is two nullable columns:

```
Institution → Campus / Department → Academic Year / Term → Academic Group
                                                               │
                                           courses.academic_group_id
                                           courses.institution_id
                                                               │
                                                    the existing Course
                                      (lectures, syllabus, notes, exams, mastery)
```

Both nullable, so a standalone course belonging to no institution is still a valid
course — which is what all eight pre-existing courses are.

There is no `CourseOffering`, `Subject`, `TeacherAssignment` or `StudentEnrollment` table.
`courses.teacher_id` already expresses teacher assignment and `course_students` already
expresses student enrolment; adding parallel tables would duplicate the engine rather than
connect to it.

## 4. One engine, three segments

Two independent mechanisms, at different altitudes:

* `academic_contexts` (student layer) describes a learner's own situation, with every
  field optional and per-segment labels, so a screen says "Grade" to a school student and
  "Semester" to a college student with no segment logic in the frontend.
* `institutions.institution_type` plus the hierarchy (institutional layer) describes the
  organisation's structure. A school need not create departments; a coaching institute is
  not forced into semesters.

Neither hardcodes a grade range, a board, an examination name or a semester number.

## 5. Authorization

Three distinct systems, never substituted for one another:

| System | Carried on | Decides |
| --- | --- | --- |
| Platform role | `users.role` | Whether you are a student, teacher or admin of the platform |
| Institution membership role | `institution_memberships.role` | `owner`, `administrator` or `member` within one institution |
| Scoped assignment | `institution_role_assignments` | Which campus, department or group a `member` has authority over |

Course access is separate again: `CourseService.get_course_for_user` admits the enrolled
student or the owning teacher. Material access is separate again:
`NoteStatus.APPROVED` for students, applied in SQL.

A permission says whether a request may call an endpoint. `institution_scope.resolve_scope`
says which rows come back, and that answer reaches the database as a `WHERE ... IN`
filter, before `LIMIT`, `OFFSET` and `COUNT`.

## 6. The measurement rules the architecture enforces

These are not presentation choices; they are built into the services.

* **Teaching coverage and student mastery are never combined.** Coverage comes from
  lecture-to-syllabus alignment; mastery comes from graded answers. Different tables,
  different services, reported as separate blocks everywhere.
* **Mastery is a materialisation, not a source of truth.** `topic_mastery` is rebuilt by
  replaying the graded answers on `practice_exams.result`, so recomputation is idempotent
  by construction and no answer is ever copied.
* **Only authoritative question-to-topic mappings count.** A model's guess is
  `provisional` and a database check constraint refuses to let it be `authoritative`.
* **Absence is reported as absence.** `has_evidence: false` with a null average, not a
  zero.
* **Cohorts below a floor are withheld**, with the sample size always shown.

## 7. AI providers

The existing abstraction is unchanged: Gemini, Groq and Ollama behind one client with
per-request timeouts and fallback, Whisper for transcription, BGE-small-en-v1.5 at 384
dimensions in pgvector. No model, dimension or provider was changed.

The application starts without AI credentials. Non-AI workflows all function; AI features
report that their provider is unavailable rather than inventing an answer.

## 8. Migration chain

`53787c837466` … → `d93c6b4e07a1` (student experience) → `e17b5a3c8d42` (flashcard decks)
→ `f28c4e5a9b13` (institution core) → `g39d5e6b0c24` (academic hierarchy) →
`h4ae6f71d835` (membership constraint fix) → `i5bf7a82e946` (course bridge, head).

Every revision additive. No applied migration was rewritten.
