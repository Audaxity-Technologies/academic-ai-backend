# Institutional Architecture Audit: Minutes Academic Intelligence Platform

**Date:** 13 November 2026  
**Auditor:** Audaxity Technologies Architecture Team  
**Scope:** `academic-ai-backend` and `audaxity_frontend`  
**Target:** Multi-Institution Academic Intelligence Transformation (School, Coaching Institute, College/University)

---

## 1. Executive Summary & Audit Overview

Minutes is an AI-powered Academic Intelligence Platform built to bridge the critical pedagogical gap between what an institution plans to teach, what educators deliver in lectures, and what students demonstrate in mastery. 

The platform currently operates on a single-tenant or direct instructor-to-student paradigm:
- A user registers as either a `student`, `teacher`, or `admin` globally.
- A teacher creates a `Course` with a globally unique `code`, uploads lecture recordings or transcripts, manages syllabus documents, and approves AI-generated notes.
- Enrolled students practice with multiple-choice questions, build topic mastery, query an AI tutor grounded in approved notes via RAG, and maintain study plans.
- Recent in-progress work has introduced an `academic_contexts` abstraction (providing optional labels for school grades, coaching batches, or college semesters) and student experience modules (`student_profiles`, `student_bookmarks`, `student_notifications`, and `topic_mastery`).

This audit analyzes the technical reality of the existing backend, frontend, and infrastructure to determine the exact architectural interventions required to support multi-institution operations without disrupting active student learning workflows.

---

## 2. Backend Architecture Audit

### 2.1 User, Identity & Authentication
- **Source Files:**
  - Model: [`app/models/user.py`](file:///M:/Audaxity_backend/academic-ai-backend/app/models/user.py#L1-L72)
  - Security Core: [`app/core/security.py`](file:///M:/Audaxity_backend/academic-ai-backend/app/core/security.py#L1-L49)
  - Auth Dependency: [`app/database/dependencies/auth.py`](file:///M:/Audaxity_backend/academic-ai-backend/app/database/dependencies/auth.py#L1-L64)
  - Constants: [`app/core/constants.py`](file:///M:/Audaxity_backend/academic-ai-backend/app/core/constants.py#L1-L24)
- **Findings:**
  - `User` table holds `id` (UUID), `email` (unique index), `password_hash`, `full_name`, `role` (enum: `student`, `teacher`, `admin`), `is_active`, `created_at`, `updated_at`.
  - Global Role Limitation: The role is a single scalar column on the `User` record (`UserRole`). A user cannot simultaneously be a teacher in one institution and a student in another, nor can they hold administrative privileges in one campus while being a teacher in another.
  - JWT Access Token: Generates standard HS256 tokens storing only `{"sub": str(user.id), "exp": ...}`. The token is completely agnostic of institution, organization scope, or tenant memberships.
  - Authentication Resolution: `get_current_user` extracts `sub`, loads the user from `UserRepository`, checks `user.is_active`, and injects the `User` entity into route handlers.

### 2.2 Course and Academic Structure
- **Source Files:**
  - Course Model: [`app/models/course.py`](file:///M:/Audaxity_backend/academic-ai-backend/app/models/course.py#L1-L128)
  - Course Service: [`app/services/course_service.py`](file:///M:/Audaxity_backend/academic-ai-backend/app/services/course_service.py#L1-L212)
  - Course Router: [`app/api/v1/courses/router.py`](file:///M:/Audaxity_backend/academic-ai-backend/app/api/v1/courses/router.py#L1-L100)
- **Findings:**
  - **Ownership:** Every `Course` is owned strictly by a single teacher (`teacher_id = ForeignKey("users.id")`). There is no provision for departmental ownership, multiple instructors, teaching assistants, or institutional catalogues.
  - **Global Code Collision:** `code` is configured with `unique=True, nullable=False, index=True`. In a multi-institutional deployment, two different institutions (or even two campuses) offering "CS101" or "MATH10" will immediately trigger unique constraint violations (`uq_courses_code`).
  - **Single Delivery vs. Reusable Concept:** `Course` conflates the *subject definition* (e.g., Data Structures) with the *operational offering* (e.g., Data Structures Fall 2026, Section B).
  - **Academic Context:** An optional `academic_context_id` foreign key was recently added ([`app/models/academic_context.py`](file:///M:/Audaxity_backend/academic-ai-backend/app/models/academic_context.py#L60-L120)), storing free-text columns (`academic_level`, `learning_group`, `academic_period`, `target_examination`, `subject_area`). While flexible for student tagging, it lacks institutional relational constraints, hierarchy enforcement, and campus partitioning.

### 2.3 Enrollment and Course Access
- **Source Files:**
  - Association Table: [`course_students` in `app/models/course.py`](file:///M:/Audaxity_backend/academic-ai-backend/app/models/course.py#L21-L38)
  - Access Control: `CourseService.get_course_for_user` ([`app/services/course_service.py#L80-L100`](file:///M:/Audaxity_backend/academic-ai-backend/app/services/course_service.py#L80-L100))
- **Findings:**
  - Enrollment is maintained via a simple join table `course_students` containing `(course_id, student_id)`.
  - Lacks temporal data (`enrolled_at`, `dropped_at`), enrollment status (`active`, `audit`, `dropped`), section assignment, or academic term boundaries.
  - Access is evaluated as: `user.role == UserRole.TEACHER and course.teacher_id == user.id` OR `user.role == UserRole.STUDENT and is_student_enrolled(course_id, user.id)`. Notice that `UserRole.ADMIN` receives empty lists or 403 Forbidden because administration access logic is currently unhandled.

### 2.4 Lecture, Transcription, Notes & Storage
- **Source Files:**
  - Lecture Model: [`app/models/lecture.py`](file:///M:/Audaxity_backend/academic-ai-backend/app/models/lecture.py#L1-L107)
  - Transcript Model: [`app/models/transcript.py`](file:///M:/Audaxity_backend/academic-ai-backend/app/models/transcript.py#L1-L56)
  - Note Model: [`app/models/note.py`](file:///M:/Audaxity_backend/academic-ai-backend/app/models/note.py#L1-L72)
  - Material Access: [`app/services/material_access.py`](file:///M:/Audaxity_backend/academic-ai-backend/app/services/material_access.py)
  - Lecture Router: [`app/api/v1/lectures/router.py`](file:///M:/Audaxity_backend/academic-ai-backend/app/api/v1/lectures/router.py#L1-L306)
- **Findings:**
  - `Lecture` is bound to `course_id`. It owns one `Transcript` and one `Note` (1:1 relationships).
  - Material Approval Workflow: Notes have statuses `draft`, `approved`, `rejected`. `material_access.py` strictly restricts students to viewing only `approved` notes. This is a solid, clean invariant that must be maintained.
  - **Local Disk Storage Hazard:** File paths (`source_path`, `transcript_path`, `pdf_path`, `html_path`, `debug_path`) are saved as relative paths in local subdirectories (`uploads/`, `uploads/syllabi/`, `uploads/question-papers/`). Paths do not segment by tenant, campus, or course hierarchy. If two institutions upload files, they share the same directory namespace.

### 2.5 Syllabus Intelligence & Version Continuity
- **Source Files:**
  - Document Model: [`app/models/syllabus_document.py`](file:///M:/Audaxity_backend/academic-ai-backend/app/models/syllabus_document.py#L1-L108)
  - Topic Model: [`app/models/syllabus.py`](file:///M:/Audaxity_backend/academic-ai-backend/app/models/syllabus.py#L1-L79)
  - Unit Model: [`app/models/syllabus_unit.py`](file:///M:/Audaxity_backend/academic-ai-backend/app/models/syllabus_unit.py#L1-L60)
  - Continuity Links: [`app/models/syllabus_topic_link.py`](file:///M:/Audaxity_backend/academic-ai-backend/app/models/syllabus_topic_link.py#L1-L75)
  - Alignment Service: [`app/services/syllabus_alignment_service.py`](file:///M:/Audaxity_backend/academic-ai-backend/app/services/syllabus_alignment_service.py)
- **Findings:**
  - Represents a core differentiator of Minutes: parses uploaded syllabi into structured hierarchies (`SyllabusUnit` -> `SyllabusTopic` with parent-child nesting).
  - Supports versioning via `SyllabusDocument.version` and `is_active` partial unique index per course (`uq_syllabus_active_course`).
  - Embeddings: `SyllabusTopic.embedding` uses `Vector(384)` with `pgvector` for semantic topic retrieval.
  - Alignment: Background jobs compare lecture transcripts against syllabus topics to measure actual lecture coverage.
  - Continuity: `syllabus_topic_links` tracks topic evolution across syllabus revisions.

### 2.6 Quizzes, PYQ, Question Topic Mapping & Student Mastery
- **Source Files:**
  - Practice Exam Model: [`app/models/practice_exam.py`](file:///M:/Audaxity_backend/academic-ai-backend/app/models/practice_exam.py#L1-L35)
  - Question Papers: [`app/models/question_paper.py`](file:///M:/Audaxity_backend/academic-ai-backend/app/models/question_paper.py#L1-L45)
  - Question Topic Mapping: [`app/models/question_topic_mapping.py`](file:///M:/Audaxity_backend/academic-ai-backend/app/models/question_topic_mapping.py#L1-L112)
  - Topic Mastery: [`app/models/topic_mastery.py`](file:///M:/Audaxity_backend/academic-ai-backend/app/models/topic_mastery.py#L1-L124)
- **Findings:**
  - `PracticeExam` stores questions and results as JSONB arrays, keyed by user and course.
  - Positional Question Identity: `QuestionTopicMapping` links questions by `(source_kind, source_id, question_index)` to `syllabus_topics.id`. It tracks provenance (`quiz_metadata`, `teacher_assigned`, `ai_generated`, `teacher_approved`) and status (`authoritative`, `provisional`, `rejected`).
  - Mastery Engine: `TopicMastery` materializes demonstrated mastery, estimated retention, and review schedules by replaying authoritative attempts. Crucially, **teaching coverage does not equal student mastery**. This separation is architecturally enforced in the database models.

### 2.7 AI Tutor, RAG & Search
- **Source Files:**
  - Conversations: [`app/models/conversation.py`](file:///M:/Audaxity_backend/academic-ai-backend/app/models/conversation.py#L1-L90)
  - RAG Chunks: [`app/models/rag_chunk.py`](file:///M:/Audaxity_backend/academic-ai-backend/app/models/rag_chunk.py#L1-L75)
  - Retriever: [`app/rag/retriever.py`](file:///M:/Audaxity_backend/academic-ai-backend/app/rag/retriever.py)
  - Service: [`app/rag/service.py`](file:///M:/Audaxity_backend/academic-ai-backend/app/rag/service.py)
- **Findings:**
  - Conversations are scoped strictly to `user_id` and `course_id`.
  - RAG retrieval searches `rag_chunks` filtering on `course_id`. Citations are dynamically filtered against approved lecture notes.
  - No cross-tenant leakage exists at the course level today, but if a course is shared across institutions without offering scoping, retrieval could inadvertently surface materials from other tenants.

### 2.8 Database Sessions & Background Tasks
- **Source Files:**
  - Session Management: [`app/database/session.py`](file:///M:/Audaxity_backend/academic-ai-backend/app/database/session.py)
  - FastAPI Dependency: [`app/database/dependencies/database.py`](file:///M:/Audaxity_backend/academic-ai-backend/app/database/dependencies/database.py)
  - Alignment Worker: [`app/services/syllabus_alignment_service.py`](file:///M:/Audaxity_backend/academic-ai-backend/app/services/syllabus_alignment_service.py#L75-L83)
- **Findings:**
  - Request-scoped sessions are created via `get_db` generator.
  - Background tasks run in-process using FastAPI's `BackgroundTasks`.
  - Inside background execution (e.g. `run_lecture_alignment`), a fresh session is spawned directly via `with SessionLocal() as db:`. There is no request context, no thread-local tenant ID, and no user context. 
  - The worker files in `app/workers` (`lecture_worker.py`, `notification_worker.py`, `queue.py`) are empty zero-byte stubs.

---

## 3. Frontend Architecture Audit

### 3.1 Routing & Navigation Structure
- **Source Files:**
  - Router Config: [`audaxity_frontend/app/routes.ts`](file:///M:/Audaxity_backend/audaxity_frontend/app/routes.ts#L1-L22)
  - Root Layout: [`audaxity_frontend/app/root.tsx`](file:///M:/Audaxity_backend/audaxity_frontend/app/root.tsx)
  - Workspace: [`audaxity_frontend/app/routes/workspace.tsx`](file:///M:/Audaxity_backend/audaxity_frontend/app/routes/workspace.tsx)
  - Student Dashboard: [`audaxity_frontend/app/routes/dashboard.tsx`](file:///M:/Audaxity_backend/audaxity_frontend/app/routes/dashboard.tsx)
- **Findings:**
  - React Router v7 configured in data-only mode (`routes.ts`).
  - Route tree:
    - `/` -> `routes/home.tsx`
    - `/login`, `/signup`
    - `/workspace` -> Student home dashboard
    - `/workspace/courses` -> Course grid
    - `/workspace/courses/:courseId` -> Course workspace (lectures, notes, AI tutor, practice)
    - `/workspace/notes`, `/workspace/bookmarks`, `/workspace/progress`, `/workspace/notifications`, `/workspace/profile`
  - There is currently **zero institutional navigation** (no organization selector, campus selector, department views, or administrator portals).
  - Navigation is hardcoded around personal student and teacher tasks.

### 3.2 Authentication & State Management
- **Source Files:**
  - Auth Context: [`audaxity_frontend/app/context/auth-context.tsx`](file:///M:/Audaxity_backend/audaxity_frontend/app/context/auth-context.tsx#L1-L95)
  - API Client: [`audaxity_frontend/app/lib/api/client.ts`](file:///M:/Audaxity_backend/audaxity_frontend/app/lib/api/client.ts#L1-L60)
- **Findings:**
  - JWT token is stored in browser `sessionStorage` (`auth_token`).
  - AuthContext fetches the authenticated user profile via `authAPI.me()`.
  - Token expiry triggers a custom DOM event `audaxity:session-expired` which clears session state and resets user context.
  - Role-based UI rendering is rudimentary: checks `user?.role === "teacher"` to display the "New course" button.

### 3.3 Design System & UI Components
- **Source Files:**
  - Stylesheets: [`audaxity_frontend/app/audaxity.css`](file:///M:/Audaxity_backend/audaxity_frontend/app/audaxity.css), [`audaxity_frontend/app/student.css`](file:///M:/Audaxity_backend/audaxity_frontend/app/student.css)
  - Components: `audaxity_frontend/app/components/workspace/*`
- **Findings:**
  - Bespoke, high-quality CSS architecture utilizing custom properties (sand/navy palette, Geist Variable font, crisp borders, semantic accessibility styles).
  - Pre-built reusable layouts: `management-panel`, `management-list`, `course-grid`, `segmented`, `empty-state`.
  - Breakpoints defined at 1100px, 800px, and 640px with reduced-motion support.
  - The design system can be reused for the institutional portal without rewriting core UI styles.

---

## 4. Existing Model Evaluation Matrix

| Existing Model | Primary Purpose | Current Ownership & Foreign Keys | Current Authorization Rules | Multi-Institution Suitability | Required Architectural Transformation |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`User`** | Platform user identity & credentials | Self (`users.id`). Global `role` enum. | JWT token `sub`. Active account check. | **Partially Suitable** (Identity only). Role model fails multi-tenancy. | Keep `User` for global authentication. Remove global role reliance; move institutional roles to `InstitutionMembership`. |
| **`Course`** | Academic subject & lecture container | Teacher (`teacher_id -> users.id`). Optional `academic_context_id`. | Owning teacher or enrolled student via `course_students`. | **Unsuitable as-is**. Global `code` unique constraint; single teacher owner; no tenant scope. | Decouple into `Subject` (catalog definition) and `CourseOffering` (term, campus, section, teacher assignment). Preserve `Course` as legacy offering bridge. |
| **`course_students`** | Enrollment join table | Binary link: `course_id` + `student_id`. | Checked in `is_student_enrolled`. | **Unsuitable**. No status, dates, or institutional group reference. | Replace/supplement with `StudentEnrollment` with lifecycle states, section pointers, and audit timestamps. |
| **`AcademicContext`** | Flexible labels for segment (school, coaching, college) | `owner_id -> users.id`. Unconstrained strings for level, group, period. | Open read/write by owner. | **Informational only**. Designed for student profile tagging, not institutional hierarchy. | Retain for independent/unaffiliated students. Connect to institutional `AcademicGroup` when an institution is attached. |
| **`StudentProfile`** | Learning preferences and accessibility | 1:1 with `User` (`user_id -> users.id`). | Owning student only. Derived from JWT. | **Suitable**. Clean personal boundary. | Preserve unchanged. Privacy boundary: institutional admins must NOT read raw personal preferences. |
| **`Lecture`** | Lecture audio, transcript, and note parent | `course_id -> courses.id`. | Inherited from `Course`. | **Suitable via Course Offering**. | Scope through `course_offering_id` (or course bridge). Add file tenant isolation. |
| **`Transcript`** | Raw speech-to-text segments | `lecture_id -> lectures.id` (1:1). | Inherited from `Lecture`. | **Suitable**. | Retain. Protect via lecture ownership. |
| **`Note`** | AI-generated lecture notes | `lecture_id -> lectures.id` (1:1). Status: `draft`, `approved`, `rejected`. | Students see only `approved`. Teachers see all for their courses. | **Suitable**. | Retain exact approval semantics. Institutional coordinators can have read-only syllabus audit access. |
| **`SyllabusDocument`** | Uploaded curriculum file & version | `course_id -> courses.id`. Unique on `(course_id, version)`. | Owning teacher. | **Suitable**. | Allow institutional department/coordinator to define master syllabus templates inherited by course offerings. |
| **`SyllabusTopic`** | Parsed syllabus unit topic with vector embeddings | `course_id -> courses.id`, optional `unit_id`, `parent_id`. Vector(384). | Inherited from `Course`. | **Suitable**. Core asset of academic engine. | Connect topic definitions to master catalog subjects. Offerings consume the active syllabus version. |
| **`SyllabusTopicLink`**| Transitive version continuity | `source_topic_id`, `target_topic_id`. | Inherited from topic courses. | **Suitable**. | Retain unchanged. |
| **`PracticeExam`** | Student MCQ practice session | `user_id -> users.id`, `course_id -> courses.id`. JSONB questions & results. | Owning student. | **Suitable**. | Retain personal practice semantics. Differentiate personal practice from institutional mock assessments. |
| **`QuestionTopicMapping`**| Question-to-syllabus attribution | `course_id`, `topic_id`, question index. Provenance & status checks. | Teacher-approved or authoritative algorithm. | **Suitable**. | Retain. Ensures explainable mastery evidence across course offerings. |
| **`TopicMastery`** | Replayed demonstrated mastery & retention | `user_id`, `course_id`, `topic_id`, optional `syllabus_document_id`. | Owning student; teacher aggregate view. | **Suitable**. Strict evidence-backed metrics. | Enable institutional aggregated reporting with strict privacy thresholding ($k \ge 5$). |
| **`Conversation`** | AI tutor chat threads | `user_id`, `course_id`. | Owning student only. | **Private Personal Asset**. | Strictly isolate: Institution admins must NOT have access to student conversational history. |
| **`RAGChunk`** | Chunked text with vector embeddings | `course_id`, `lecture_id`, `note_id`. Vector(384). | Filtered by course access. | **Suitable**. | Add tenant isolation filter to ensure vector searches never bleed cross-institution boundaries. |
| **`StudentBookmark`** | Bookmarked lectures, notes, cards | `user_id`, polymorphic target. | Owning student only. | **Suitable**. Personal. | Retain unchanged. |
| **`StudentNotification`**| Idempotent user notifications | `user_id`, `kind`, `event_key`. | Owning user only. | **Suitable**. | Retain. Add institutional notification categories. |

---

## 5. Architectural Deficiencies, Inconsistencies & Risks

1. **Global Unique Constraint on Course Code (`courses.code`):**
   - In `app/models/course.py`, `code` is globally unique. This makes multi-tenancy impossible without changes, as multiple schools or colleges will have courses named `MATH101`, `ENG10`, or `PHYS101`.
2. **Single Global User Role:**
   - In `app/models/user.py`, `role: Mapped[UserRole]` restricts each person to one static role across the entire platform. Real educators often teach at an institute while taking specialized courses elsewhere, or act as an admin in one campus while lecturing in another.
3. **Hardcoded Local Filesystem Paths:**
   - Upload paths in `app/api/v1/lectures/router.py`, `app/api/v1/syllabus/router.py`, and `app/api/v1/question_papers.py` resolve to `uploads/`, `uploads/syllabi/`, and `uploads/question-papers/`. Files are placed in a flat directory structure without tenant, campus, or course namespace isolation.
4. **Unscoped Background Task DB Sessions:**
   - In `app/services/syllabus_alignment_service.py`, `run_lecture_alignment` uses `with SessionLocal() as db:` directly. Because there is no tenant context propagation, background workers operate without authorization boundaries.
5. **Deleted Placeholder Routers:**
   - An earlier iteration of the repository contained placeholder routes (`departments`, `faculty`, `institutions`, `students`) with empty 0-byte models and unauthenticated responses. The recent student experience pass deleted these files to eliminate security vulnerabilities. The institutional architecture must design these entities properly from scratch.
6. **No Hierarchical Partitioning:**
   - There are currently no abstractions for `Campus`, `Department`, `AcademicYear`, `Semester`, `Section`, or `Batch`.
7. **No Institutional Tenant Boundary:**
   - Queries currently filter solely on `course_id` or `user_id`. There is no mechanism to enforce an `institution_id` boundary across requests.

---

## 6. Audit Conclusion & Architectural Directives

The existing Minutes academic intelligence engine (syllabus parsing, transcript alignment, question mapping, topic mastery replay, and RAG retrieval) is technically sound and operational. 

However, multi-institutional operation requires a non-destructive foundational layer:
- The `User` entity must remain the root identity, but authorization must transition to an **InstitutionMembership** model.
- The `Course` model must be decoupled into a reusable **Subject** (curriculum definition) and a time-bound, group-bound **CourseOffering**.
- Strict tenant scoping must be introduced across API dependencies, database queries, file storage paths, and background tasks.
- Existing single-teacher courses and independent student data must continue to function without disruption.
