# Final checkpoint implementation report

What was implemented, integrated, corrected and preserved on 13–14 November 2026.

Companions: [recovery](REPOSITORY_RECOVERY_REPORT.md) ·
[architecture](FINAL_ARCHITECTURE.md) · [database](DATABASE_AND_MIGRATION_REPORT.md) ·
[security](SECURITY_AND_PERMISSION_REPORT.md) · [tests](TEST_AND_VERIFICATION_REPORT.md) ·
[demo](DEMO_GUIDE.md) · [setup](LOCAL_SETUP_AND_RUN.md) ·
[limitations](KNOWN_LIMITATIONS.md).

## 1. Status

**CONDITIONALLY DEMO READY.** The institution, teacher-access and student journeys work
against real PostgreSQL and were exercised over HTTP and in a browser. Two limitations
must be disclosed when presenting: the institutional views have no frontend screens, and
the lecture-to-notes pipeline needs AI credentials and was not re-run in this checkpoint.
Both are in [Known limitations](KNOWN_LIMITATIONS.md) §1.

## 2. Phase 2.1: which issues were real

| Issue | Verdict | Resolution |
| --- | --- | --- |
| Scoped list authorization | **Real** | `institution_scope.py` resolves what a context may see; repositories apply it in SQL before `LIMIT`, `OFFSET` and `COUNT` |
| Membership role CHECK constraint | **Real** | The migration permitted only `owner, administrator` while the ORM allowed `member`. Fixed by `h4ae6f71d835`, verified against PostgreSQL |
| Suspended member could be granted a scoped role | **Real** | `assign_scoped_role` now checks `membership.status` and refuses with 409 |
| `AcademicGroup.academic_term_id` missing | **False alarm** | Present on model, migration and database |
| Self-escalation via role assignment | **False alarm** | Route requires `role.assign`, which only owner and administrator hold |
| Cross-institution scope references | **False alarm** | Already validated |
| Academic years and terms not scoped | **Intentional** | They carry no scope; documented in the security report §3 |

## 3. The integration that was necessary

Per the feature-freeze exception, the justification:

1. **Blocked workflow** — Scenario D, institutional academic visibility, and the loop
   from institution to student. An institution could describe its entire hierarchy and no
   course, lecture, syllabus or mastery record could belong to any of it.
2. **Why the architecture could not support it** — there was no column and no association
   table joining `courses` to `institutions` or `academic_groups`. Nothing could be
   reused.
3. **Why this is the smallest viable solution** — two nullable columns on the existing
   `courses` table. `Subject`, `CourseOffering`, `TeacherAssignment` and
   `StudentEnrollment` were rejected because `courses.teacher_id` and `course_students`
   already carry teacher assignment and student enrolment.

On top of that bridge, `institution_academic_service.py` reports structure, teaching
activity and cohort mastery by reading the **existing** coverage and mastery services. No
second calculation of either exists.

## 4. Files added

| File | Purpose |
| --- | --- |
| `app/services/institution_scope.py` | Resolves a member's visible scope from their live assignments |
| `app/services/institution_academic_service.py` | The institution's academic view and the course bridge |
| `app/api/v1/institutions/academic_link_router.py` | Overview, courses, people, link, unlink |
| `alembic/versions/h4ae6f71d835_fix_membership_role_constraint.py` | Corrective, additive |
| `alembic/versions/i5bf7a82e946_link_courses_to_institutions.py` | Two nullable columns |
| `scripts/seed_demo.py` | Idempotent demo data for all three segments |
| `scripts/smoke_demo.py` | 29 end-to-end checks over HTTP |
| `tests/test_institution_scope.py` | 19 tests for the scope boundary |
| `docs/FINAL_CHECKPOINT/*` | This set of documents |

## 5. Files changed

| File | Change |
| --- | --- |
| `app/repositories/academic_structure_repository.py` | `allowed_ids` filter on every list, count and tree query |
| `app/services/academic_structure_service.py` | Listings resolve and apply the caller's scope; suspended members refused a role |
| `app/api/v1/institutions/academic_structure_router.py` | Every listing passes its tenant context |
| `app/api/v1/institutions/router.py` | Mounts the academic link router |
| `app/models/course.py` | `institution_id`, `academic_group_id` — both nullable |

## 6. What was preserved

The whole academic engine — courses, enrolment, lectures, transcription, notes and
approval, syllabus parsing, versioning and alignment, coverage, RAG, the AI tutor,
practice exams, question-to-topic mappings, student mastery — is untouched.

The whole student experience is untouched and still passing: dashboard, My Courses, notes
library, note reader, bookmarks, Understanding, notifications, profile and preferences,
the exam preparation studio with its seven question kinds and five practice modes, and
flashcards with decks, four grades and the revision queue.

All of the institutional Phase 1 and Phase 2 work was kept and extended. Nothing was
reimplemented because another approach looked cleaner, and no migration was rewritten.

## 7. Results

* Backend: **293 passed, 9 skipped** (from 274/9 on arrival).
* Frontend: `typecheck` passes; `build` passes.
* Migrations: applied to head `i5bf7a82e946`; every pre-existing row count unchanged.
* PostgreSQL: available and used; the membership constraint fix verified directly.
* Smoke test: **29 passed, 0 failed** over HTTP.
* Browser: student signed in, dashboard rendered with honest empty states, enrolled
  course listed.

## 8. Remaining blockers

**No P0 blockers.** The application starts, migrates, seeds, serves and signs in; tenant
isolation and scope restriction are enforced and tested.

**P1, to disclose rather than fix before demonstrating:** institutional screens are
API-only, and the teacher pipeline needs credentials and a rehearsal.

## 9. Student module status

| Module | State |
| --- | --- |
| Dashboard, My Courses, Notes library, Note reader, Bookmarks, Understanding, Notifications, Profile | Working end to end |
| Exam preparation studio | Working end to end; generation needs an AI provider |
| Flashcards and spaced repetition | Working end to end; generation needs an AI provider |
| AI tutor | Working with limitations: needs a provider; UI is the course workspace tab |
| Student mastery | Working end to end |
| PYQ intelligence | Backend working; no review-of-uncertain-mappings UI |
| Study planner | Working with limitations; no exam schedules or adaptive rescheduling |
| Mock tests, AI viva | Not implemented |
| Institution academic views | Backend only, by design for this checkpoint |
