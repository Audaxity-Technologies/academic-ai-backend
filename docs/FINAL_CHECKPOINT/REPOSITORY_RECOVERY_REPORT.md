# Repository recovery report

What the repository actually contained on 13–14 November 2026, and how the interrupted
institutional work was reconciled with the student-experience work already in progress.

Read against the source and the live database, not against the implementation reports.
Where they disagreed, the code won and the documentation was corrected.

## 1. The situation on arrival

The previous session ran out of credits part-way through the institutional work. Two
streams of work existed side by side:

* **Student experience** — Phases 0, 1, 2, 3 and 5 of
  [the student plan](../../STUDENT_EXPERIENCE_IMPLEMENTATION_PLAN.md): the academic
  context, student shell and dashboard, notes library, bookmarks, preferences,
  notifications, the exam preparation studio, and flashcard decks with the four-grade
  rating. Migration `e17b5a3c8d42` was written but **not applied**.
* **Institutional architecture** — Phases 1 and 2: institutions, settings, memberships,
  campuses, departments, academic years, terms, groups and scoped role assignments, with
  migrations `f28c4e5a9b13` and `g39d5e6b0c24`, neither applied.

The two streams had already been reconciled by whoever wrote the institutional work:
`f28c4e5a9b13` chains onto `e17b5a3c8d42`, and the institutional router is mounted
in `app/api/v1/router.py` alongside the student router. **Nothing had to be merged by
hand, and nothing was in conflict.**

One earlier interaction between the streams is worth recording. During the student work,
five zero-byte model files, five zero-byte services, four zero-byte repositories and four
placeholder router packages — `institutions`, `departments`, `faculty`, `students` — were
deleted because they were unauthenticated endpoints returning `{"message": "..."}` with
no implementation behind them. The institutional work subsequently created a real
`app/api/v1/institutions/` package and a real `app/models/institution.py`. The deletion
removed scaffolding; the institutional work supplied substance. No institutional code was
lost.

## 2. What was already implemented and working

| Area | State on arrival |
| --- | --- |
| Lecture pipeline, notes, approval, transcripts | Working, untouched |
| Syllabus intelligence: parsing, versioning, alignment, coverage, continuity | Working, untouched |
| RAG, AI tutor, practice exams, question-to-topic mappings, student mastery | Working, untouched |
| Student experience Phases 0–3 and 5 | Working, migration `e17b5a3c8d42` pending |
| Institution core and academic hierarchy | Implemented with 141-ish tests passing; migrations pending |
| Backend test suite | 274 passed, 9 skipped |

## 3. What was partially implemented

* **Phase 2.1 hardening had not started.** The Phase 2 report named scoped-list
  authorization as a known limitation and it was still open.
* **The institutional hierarchy connected to nothing.** `courses` had no
  `institution_id` and no `academic_group_id`, so campuses, departments and groups could
  be created and no course, lecture, syllabus or mastery record could belong to any of
  them.

## 4. What was broken

Three defects, all confirmed by reading the code and the database rather than the reports.

1. **The membership role constraint disagreed with the model.** Migration
   `f28c4e5a9b13` created `CHECK (role IN ('owner', 'administrator'))`. The ORM added
   `ROLE_MEMBER = "member"`, which every scoped role assignment depends on — a campus
   administrator *is* a member whose access comes from an assignment. Against PostgreSQL
   every member membership would have been rejected. The test suite could not catch it:
   it builds SQLite tables from the ORM metadata, so it exercised the model's constraint
   rather than the deployed one.
2. **List endpoints ignored scope entirely.** `list_campuses` filtered by
   `institution_id` and nothing else, and `count_campuses` agreed with it. A member
   assigned to one campus received every campus in the institution, with a total to
   match. The same pattern held for departments, groups, the group tree, child listings
   and role assignments. `validate_campus_access` existed and was only ever consulted by
   single-resource routes.
3. **A suspended member could be granted a scoped role.** `assign_scoped_role` checked
   that a membership existed and returned the message "User does not have an active
   membership in this institution" without ever checking `status`.

## 5. What was a false alarm

* **`AcademicGroup.academic_term_id`** — the Phase 2.1 prompt asked whether this
  relationship was missing. It is present on the model, in the migration and in the
  database. No change needed.
* **Self-escalation through role assignment** — the route requires `role.assign`, which
  only `owner` and `administrator` hold. A campus administrator is a `member` and cannot
  reach it. Already correct, deny-by-default.
* **Cross-institution scope references** — `assign_scoped_role` already validates that
  the campus, department or group belongs to the institution. Already correct.

## 6. Migrations found and their state

| Revision | Content | State on arrival |
| --- | --- | --- |
| `d93c6b4e07a1` | Student experience | **Applied** |
| `e17b5a3c8d42` | Flashcard decks | Pending |
| `f28c4e5a9b13` | Institution core | Pending |
| `g39d5e6b0c24` | Academic hierarchy | Pending |

The database was at `d93c6b4e07a1` with 28 tables. Nothing was partially applied.

## 7. What was reused without modification

The entire academic engine: courses, enrolment, lectures, transcription, notes and their
approval workflow, syllabus parsing and versioning, lecture-to-syllabus alignment,
coverage, RAG retrieval, the AI tutor, practice exams, question-to-topic mappings and
student mastery. The institutional work is a layer above these, not a replacement for
them, and no parallel engine was introduced.

The whole student experience was preserved, including the dashboard, notes library,
bookmarks, preferences, notifications, the exam preparation studio and flashcard decks.

## 8. What needed integration

One relationship, and only one: a course had no way to belong to an institution or an
academic group. That gap is what made the institutional hierarchy an isolated set of
administrative tables. It is resolved by two nullable columns on the existing `courses`
table — not by a `CourseOffering`, `Subject`, `TeacherAssignment` or `StudentEnrollment`
table, because `courses.teacher_id` and `course_students` already carry teacher
assignment and student enrolment.

## 9. What had to be fixed before a demonstration

Everything in §4, plus the two integration pieces: the course bridge and an institutional
academic view that reads from the existing coverage and mastery services. All are done.
See [the implementation report](FINAL_CHECKPOINT_IMPLEMENTATION_REPORT.md).
