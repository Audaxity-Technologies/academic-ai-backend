# Institutional Migration Strategy: Minutes Academic Intelligence Platform

**Date:** 13 November 2026  
**Document:** Zero-Downtime Data Migration, Backward Compatibility, and Backfill Engineering  
**Scope:** Safeguarding Active Learning Pipelines while Introducing Multi-Tenancy

---

## 1. Migration Philosophy & Prime Directives

Minutes is an active academic intelligence platform with live student and teacher workloads. The ongoing student experience implementation must be preserved.

```mermaid
graph TD
    subgraph Non-Destructive Invariant
        Legacy[Legacy Single-Teacher Courses] -->|Continue Unchanged| Engine[Academic Intelligence Engine]
        NewOfferings[Institutional Course Offerings] -->|Bridged via legacy_course_id| Engine
        
        Engine --> SyllabusIntelligence[Syllabus & Transcript Alignment]
        Engine --> MasteryEngine[Question Mapping & Topic Mastery]
        Engine --> StudentWorkspace[Student Workspace & AI Tutor]
    end
```

### Directives
1. **Zero Destructive Migrations:** No existing table, column, constraint, or foreign key will be dropped or renamed during initial institutional onboarding.
2. **Independent / Legacy Course Continuity:** Courses created by individual teachers without institutional affiliation must continue to function normally.
3. **Additive-First Schema Evolution:** All institutional entities (`institutions`, `campuses`, `departments`, `subjects`, `course_offerings`, `institution_memberships`) are introduced as new, additive tables.
4. **Preserve Student Learning History:** Existing practice exams, question mappings, notes, and topic mastery records remain untouched.

---

## 2. Existing Data Implications & Handling

| Existing Entity | Current State | Risk Analysis | Migration Handling Strategy |
| :--- | :--- | :--- | :--- |
| **`users`** | Single scalar `role` enum (`student`, `teacher`, `admin`). | If `users.role` is removed, existing auth checks break. | **Keep `users.role` as fallback.** Use `InstitutionMembership.role` when acting within an institutional context. Users retain their login credentials. |
| **`courses`** | `code` is globally unique (`uq_courses_code`). Single `teacher_id`. | New institutions will have conflicting course codes (e.g., `CS101`). | **Preserve `courses` table.** For institutional courses, auto-generate synthetic internal codes (`inst_<id>_<slug>`) on `courses`, while the human-readable code lives on `subjects.code` (scoped to `institution_id`). |
| **`course_students`** | Simple `(course_id, student_id)` join table. | Lacks enrollment lifecycle status. | **Keep `course_students` synchronized.** When `StudentEnrollment` is created, mirror it into `course_students` so legacy queries remain valid. |
| **`academic_contexts`** | Free-text fields (`academic_level`, etc.) used in student profiles. | Independent of institutional hierarchy. | **Retain as-is.** Add an optional `academic_group_id` foreign key. Institutional courses link to both for full backward compatibility. |
| **`topic_mastery`** | Replayed demonstrated mastery & retention. | Modifying columns breaks idempotent replay engine. | **Zero modifications.** Mastery is tied to `(user_id, course_id, topic_id)`. Institutional reporting aggregates over these rows via `course_offerings.legacy_course_id`. |
| **`rag_chunks`** | Vector embeddings for course lecture notes. | Vector search could bleed across tenants if not filtered. | **Filter by `course_id`.** Since each offering links to a distinct `Course`, course-scoped RAG retrieval guarantees tenant isolation naturally. |

---

## 3. Step-by-Step Migration Execution Sequence

### Step 1: Additive Schema Creation (Alembic Migration A)
Create all new institutional tables without altering any existing tables:
- `institutions`
- `institution_settings`
- `campuses`
- `departments`
- `academic_programmes`
- `academic_years`
- `academic_terms`
- `academic_groups`
- `subjects`
- `course_offerings`
- `teacher_assignments`
- `student_enrollments`
- `institution_memberships`
- `invitations`
- `audit_logs`

*Verification Check:* Run full backend test suite (`pytest tests/`). All 27 existing permission and student experience tests must pass with zero errors.

---

### Step 2: Bridge Linking (Alembic Migration B)
Add non-breaking, nullable linkage columns:
- Add `institution_id` (`UUID`, nullable, foreign key -> `institutions.id`) to `courses`.
- Add `course_offering_id` (`UUID`, nullable, foreign key -> `course_offerings.id`) to `courses`.
- Add `academic_group_id` (`UUID`, nullable, foreign key -> `academic_groups.id`) to `academic_contexts`.

*Invariant:* All columns are `NULLABLE` with `default=None`. Zero legacy rows are altered.

---

### Step 3: Legacy Data Backfill Utility (Idempotent Script)
A safe CLI utility (`scripts/backfill_institutional_data.py`) supports two operational modes:

#### Mode A: Keep Unaffiliated (Default)
Existing courses remain independent (`institution_id IS NULL`). Teachers and students interact with them exactly as they do today.

#### Mode B: Migrate to a Specific Institution
When an existing single-teacher deployment transitions into an institutional deployment:
1. Locate or create target `Institution` (e.g. "Acme Academy").
2. For each legacy teacher:
   - Create an `InstitutionMembership` with `role = 'teacher'`.
3. For each legacy course:
   - Create a `Subject` entry in the institutional catalog with `name = course.name`, `code = course.code`.
   - Create a `CourseOffering` pointing to the subject, with `legacy_course_id = course.id`.
   - Create a `TeacherAssignment` linking the course offering to `course.teacher_id`.
   - For all students in `course_students`, create `StudentEnrollment` and `InstitutionMembership` (role: `student`).
   - Update `courses.institution_id` with target `institution.id`.

```python
def backfill_course_to_institution(db: Session, course_id: UUID, institution_id: UUID):
    course = db.query(Course).filter(Course.id == course_id).one()
    
    # 1. Ensure subject in catalog
    subject = Subject(
        institution_id=institution_id,
        code=course.code,
        name=course.name,
        description=course.description,
    )
    db.add(subject)
    db.flush()
    
    # 2. Create offering
    offering = CourseOffering(
        institution_id=institution_id,
        subject_id=subject.id,
        legacy_course_id=course.id,
        status="in_progress",
    )
    db.add(offering)
    db.flush()
    
    # 3. Create teacher assignment
    assignment = TeacherAssignment(
        course_offering_id=offering.id,
        teacher_id=course.teacher_id,
        role="primary_instructor",
    )
    db.add(assignment)
    
    # 4. Mirror enrollments
    for student in course.students:
        enrollment = StudentEnrollment(
            course_offering_id=offering.id,
            student_id=student.id,
            status="enrolled",
        )
        db.add(enrollment)
        
    course.institution_id = institution_id
    db.commit()
```

---

## 4. Verification and Integrity Check Suite

Before promoting any migration to production, an automated verification script checks:
1. **Row Count Parity:** Verify that `COUNT(*)` across `users`, `courses`, `lectures`, `notes`, `transcripts`, `syllabus_documents`, `topic_mastery` is identical before and after migration.
2. **Null Safety:** Verify that all legacy courses with `institution_id IS NULL` can still be fetched via `GET /api/v1/courses/` by their owning teacher.
3. **Mastery Replay Integrity:** Execute `TopicMasteryService.recompute_course_mastery` on test courses and verify that demonstrated mastery values match pre-migration records exactly.
4. **Student Workspace Verification:** Verify that `GET /api/v1/student/home` returns accurate counts and courses for enrolled students.

---

## 5. Rollback Plans

| Migration Step | Rollback Action | Risk Level |
| :--- | :--- | :--- |
| **Step 1 (Additive Tables)** | `alembic downgrade -1` drops newly created institutional tables. No legacy data touched. | **Zero Risk** |
| **Step 2 (Nullable Foreign Keys)** | `alembic downgrade -1` drops nullable columns `institution_id` and `course_offering_id` from `courses`. | **Zero Risk** |
| **Step 3 (Backfill Script)** | Execute `scripts/rollback_backfill.py` which sets `courses.institution_id = NULL` and deletes created `CourseOffering` and `Subject` rows. | **Low Risk** (Operates in isolated transaction) |
