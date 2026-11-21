# Institutional Domain Model: Minutes Academic Intelligence Platform

**Date:** 13 November 2026  
**Document:** Domain Entity Specification and Multi-Tenancy Architecture  
**Scope:** Data Models, Relationships, Tenant Boundaries, and Academic Hierarchies

---

## 1. Multi-Tenancy Architecture Definition

Minutes adopts a **Shared Database, Shared Schema with Explicit Tenant Ownership and Membership-Scoped Authorization**.

```mermaid
graph TD
    subgraph Multi-Tenancy Boundary
        TenantContext[Tenant Context: Current Institution]
        User[User Identity: Global Root]
        Membership[Institution Membership: Role + Scope]
        Resource[Tenant Scoped Entities: Campus, Dept, Offering]
        
        User -->|Authenticates Globally| Token[JWT Access Token]
        Token -->|Selects Active Context| TenantContext
        TenantContext -->|Validates via| Membership
        Membership -->|Authorizes Access to| Resource
    end
```

### 1.1 Multi-Tenancy Evaluation

| Tenancy Strategy | Pros | Cons | Verdict for Minutes |
| :--- | :--- | :--- | :--- |
| **Database-per-tenant** | Complete physical data isolation. Simpler backup per tenant. | High operational cost; complex connection pooling; migrations must run across hundreds of DBs; cross-tenant analytics impossible; users belonging to multiple institutions require fragmented accounts. | **Rejected**. Severe operational friction and incompatibility with cross-institution users. |
| **Schema-per-tenant** | Strong logical separation; PostgreSQL schema search path. | Alembic migration overhead across schemas; connection pool scaling issues; dynamic DDL generation; fails when users belong to multiple institutions. | **Rejected**. Fragile schema migration management and high resource overhead. |
| **Shared Database, Shared Schema with Row Security (RLS)** | Native DB-level enforcement; strong defense-in-depth. | Difficult integration with SQLAlchemy connection pooling; transaction-level `SET LOCAL` state leaks if pooling misconfigured; complex bypass for platform admin reporting; performance degradation on joins with vector search. | **Deferred**. High operational complexity for initial rollout; can be layered on later as defense-in-depth. |
| **Shared Database, Shared Schema with Institution-Scoped Records & Membership Authorization** | Highly performant; clean connection pooling; simple migrations via Alembic; single user identity across institutions; natural support for students attending both school and coaching. | Strict discipline required in query construction; tenant filtering must be guaranteed at the repository and service layer. | **Recommended & Adopted**. Best fit for modern cloud SaaS and Minutes' architectural requirements. |

---

## 2. Answers to Core Multi-Tenancy Architectural Questions

### 1. Can one user belong to multiple institutions?
**Yes.** A user exists once in the global `users` table (`User.id`). Their relationship to institutions is captured in `institution_memberships`. An individual can be a student in "Springfield High School" and simultaneously a student in "Apex IIT-JEE Coaching".

### 2. Can a teacher teach at multiple institutions?
**Yes.** A teacher has a distinct `InstitutionMembership` for each institution where they teach, with distinct roles, permissions, department affiliations, and teacher assignments.

### 3. Can a student belong to multiple institutions?
**Yes.** A student can belong to multiple institutions simultaneously without multiple accounts or credential switching. In the UI, they switch between institutional workspaces via an institution switcher.

### 4. Can a user have different roles in different institutions?
**Yes.** Roles are attributes of the `InstitutionMembership` record, not the global `User` record. A user can be an `InstitutionAdministrator` at Campus A and a `Teacher` or `Student` at Campus B.

### 5. Can a user be both a teacher and an administrator in the same institution?
**Yes.** A user may hold an administrative role (e.g., `AcademicCoordinator` or `DepartmentHead`) while being assigned to teach specific course offerings via `TeacherAssignment`.

### 6. Can one institution have multiple campuses?
**Yes.** The `campuses` table links directly to `institutions.id`. Each campus can represent a physical location, satellite center, or branch.

### 7. Can users have access to multiple campuses?
**Yes.** An `InstitutionMembership` can have a `campus_id = NULL` (designating an institution-wide scope, such as an Institution Owner or Academic Director) or a specific `campus_id` (limiting the user's administrative authority to that branch). Furthermore, a user may hold multiple memberships across campuses if necessary.

### 8. Can a course exist in a reusable academic catalogue and be offered to multiple groups?
**Yes.** The architecture explicitly separates the reusable subject definition (`Subject` / `CatalogCourse`) from the operational delivery (`CourseOffering`). For instance, "Physics 101" is defined once in the catalog, and five distinct `CourseOffering` records are created for Fall 2026 across different sections and campuses.

### 9. How are student enrolments connected to course offerings?
**Via `StudentEnrollment`.** Students enroll in specific `CourseOffering` records. The offering defines the academic term, section, campus, syllabus version, and assigned teachers.

### 10. How do we prevent one institution from accessing another institution's data?
- Every institution-owned entity carries an indexed `institution_id` foreign key.
- All incoming API requests targeting institutional resources must provide the active institution context (via header `X-Institution-Id` or path parameter `{institution_id}`).
- The authorization dependency validates that the requesting user possesses an active `InstitutionMembership` with required permissions in that specific institution.
- All repository queries enforce `WHERE institution_id = :current_institution_id`.
- Foreign key relations prevent cross-institution references (e.g., a CourseOffering cannot reference a Subject from another institution).

---

## 3. Configurable Academic Hierarchy (School vs. Coaching vs. College)

Minutes must not hardcode an inflexible hierarchy. It models academic structures through configurable building blocks.

```mermaid
graph TD
    subgraph Configurable Hierarchy
        Institution --> Campus
        Campus --> Department["Department / Division (Optional)"]
        Department --> AcademicProgramme["Programme / Stream / Grade-Level"]
        AcademicProgramme --> AcademicYear
        AcademicYear --> AcademicTerm["Term / Semester / Cycle"]
        AcademicTerm --> AcademicGroup["Academic Group: Section / Batch"]
        
        Subject["Subject / Catalog Course"] --> CourseOffering["Course Offering (The Actual Class)"]
        AcademicGroup --> CourseOffering
        AcademicTerm --> CourseOffering
        Campus --> CourseOffering
    end
```

### Comparison Across Institution Types

| Structural Level | School Hierarchy | Coaching Institute Hierarchy | College / University Hierarchy |
| :--- | :--- | :--- | :--- |
| **Root Tenant** | Institution ("Oakridge International") | Institution ("Allen Career Institute") | Institution ("Stanford University") |
| **Physical Scope** | Campus ("North Campus") | Campus ("Kota Central") | Campus ("Main Campus") |
| **Organizational Division** | *None* or "Senior Wing" | *None* or "Medical Division" | Department ("Computer Science") |
| **Academic Programme** | Grade Level ("Grade 10 - CBSE") | Target Exam ("JEE Advanced 2027") | Degree Programme ("B.Tech Computer Science") |
| **Calendar Cycle** | Academic Year ("2026-2027") | Academic Session ("2026-2027") | Academic Year ("2026-2027") |
| **Sub-Period** | Term ("Term 1", "Term 2") | Phase / Cycle ("Phase 1", "Crash Course")| Semester ("Semester 3", "Fall 2026") |
| **Student Cohort** | Section ("Section A", "Section B") | Batch ("Morning Batch A1", "Weekend B") | Section ("Section 1", "Lab Group 2") |
| **Catalogue Definition** | Subject ("Grade 10 Mathematics") | Subject ("Rotational Mechanics") | Catalog Course ("CS106B - Programming Abstractions") |
| **Delivery Vehicle** | **CourseOffering** (Term 1, Sec A) | **CourseOffering** (Phase 1, Batch A1) | **CourseOffering** (Fall 2026, Section 1) |

---

## 4. Proposed Institutional Domain Entities

### 4.1 Tenant & Organization Structure

#### `Institution`
Represents the educational institution (the tenant boundary).
- `id`: `UUID` (PK)
- `slug`: `VARCHAR(100)` (Unique, URL-safe identifier)
- `name`: `VARCHAR(255)` (Full institution name)
- `institution_type`: `ENUM('school', 'coaching', 'college', 'enterprise')`
- `website`: `VARCHAR(255)` (Optional)
- `logo_url`: `VARCHAR(1000)` (Optional)
- `is_active`: `BOOLEAN` (Default: `True`)
- `created_at`: `TIMESTAMP WITH TIME ZONE`
- `updated_at`: `TIMESTAMP WITH TIME ZONE`

#### `InstitutionSettings`
Configurable operational flags, hierarchy terminology, and privacy parameters.
- `institution_id`: `UUID` (PK, FK -> `institutions.id` ON DELETE CASCADE)
- `hierarchy_config`: `JSONB` (Stores active tiers, custom terminology labels: e.g. `{"level_name": "Grade", "group_name": "Section", "period_name": "Term"}`)
- `min_aggregation_size`: `INTEGER` (Default: `5`, minimum student count required before displaying aggregate mastery analytics)
- `allow_student_ai_conversations`: `BOOLEAN` (Default: `True`)
- `enable_pyq_intelligence`: `BOOLEAN` (Default: `True`)
- `created_at`: `TIMESTAMP WITH TIME ZONE`
- `updated_at`: `TIMESTAMP WITH TIME ZONE`

#### `Campus`
Physical or regional branches of an institution.
- `id`: `UUID` (PK)
- `institution_id`: `UUID` (FK -> `institutions.id` ON DELETE CASCADE, Index)
- `name`: `VARCHAR(255)` (e.g., "South Campus", "Koramangala Center")
- `code`: `VARCHAR(50)` (e.g., "CAMP-01")
- `address`: `TEXT` (Optional)
- `timezone`: `VARCHAR(50)` (Default: "Asia/Kolkata")
- `is_active`: `BOOLEAN` (Default: `True`)
- `created_at`: `TIMESTAMP WITH TIME ZONE`
- `updated_at`: `TIMESTAMP WITH TIME ZONE`
- **Constraints:** `UNIQUE (institution_id, code)`

#### `Department`
Academic departments (primarily colleges, universities, or large schools).
- `id`: `UUID` (PK)
- `institution_id`: `UUID` (FK -> `institutions.id` ON DELETE CASCADE, Index)
- `campus_id`: `UUID` (Nullable, FK -> `campuses.id` ON DELETE SET NULL, Index)
- `name`: `VARCHAR(255)` (e.g., "Department of Computer Science")
- `code`: `VARCHAR(50)` (e.g., "CSE")
- `is_active`: `BOOLEAN` (Default: `True`)
- `created_at`: `TIMESTAMP WITH TIME ZONE`
- `updated_at`: `TIMESTAMP WITH TIME ZONE`
- **Constraints:** `UNIQUE (institution_id, code)`

#### `AcademicProgramme`
Degree programme, curriculum stream, or competitive examination track.
- `id`: `UUID` (PK)
- `institution_id`: `UUID` (FK -> `institutions.id` ON DELETE CASCADE, Index)
- `department_id`: `UUID` (Nullable, FK -> `departments.id` ON DELETE SET NULL, Index)
- `name`: `VARCHAR(255)` (e.g., "B.Tech in Artificial Intelligence", "Grade 10 ICSE", "NEET 2-Year Intensive")
- `code`: `VARCHAR(50)` (e.g., "BTECH-AI", "G10-ICSE", "NEET-2YR")
- `duration_years`: `INTEGER` (Nullable)
- `is_active`: `BOOLEAN` (Default: `True`)
- `created_at`: `TIMESTAMP WITH TIME ZONE`
- `updated_at`: `TIMESTAMP WITH TIME ZONE`
- **Constraints:** `UNIQUE (institution_id, code)`

---

### 4.2 Academic Calendar & Cohorts

#### `AcademicYear`
The operational academic year / cycle.
- `id`: `UUID` (PK)
- `institution_id`: `UUID` (FK -> `institutions.id` ON DELETE CASCADE, Index)
- `name`: `VARCHAR(100)` (e.g., "2026-2027")
- `start_date`: `DATE` (Nullable)
- `end_date`: `DATE` (Nullable)
- `is_current`: `BOOLEAN` (Default: `False`)
- `created_at`: `TIMESTAMP WITH TIME ZONE`
- `updated_at`: `TIMESTAMP WITH TIME ZONE`
- **Constraints:** `UNIQUE (institution_id, name)`

#### `AcademicTerm`
Sub-periods within an academic year (Semesters, Trimesters, Terms, Cycles).
- `id`: `UUID` (PK)
- `institution_id`: `UUID` (FK -> `institutions.id` ON DELETE CASCADE, Index)
- `academic_year_id`: `UUID` (FK -> `academic_years.id` ON DELETE CASCADE, Index)
- `name`: `VARCHAR(100)` (e.g., "Semester 1", "Term 2", "Crash Course Phase A")
- `start_date`: `DATE` (Nullable)
- `end_date`: `DATE` (Nullable)
- `is_active`: `BOOLEAN` (Default: `True`)
- `created_at`: `TIMESTAMP WITH TIME ZONE`
- `updated_at`: `TIMESTAMP WITH TIME ZONE`
- **Constraints:** `UNIQUE (academic_year_id, name)`

#### `AcademicGroup`
The student cohort / class section / batch.
- `id`: `UUID` (PK)
- `institution_id`: `UUID` (FK -> `institutions.id` ON DELETE CASCADE, Index)
- `campus_id`: `UUID` (Nullable, FK -> `campuses.id` ON DELETE CASCADE, Index)
- `programme_id`: `UUID` (Nullable, FK -> `academic_programmes.id` ON DELETE SET NULL, Index)
- `academic_year_id`: `UUID` (Nullable, FK -> `academic_years.id` ON DELETE SET NULL, Index)
- `name`: `VARCHAR(100)` (e.g., "Section A", "Batch Alpha", "Morning Group")
- `capacity`: `INTEGER` (Nullable)
- `is_active`: `BOOLEAN` (Default: `True`)
- `created_at`: `TIMESTAMP WITH TIME ZONE`
- `updated_at`: `TIMESTAMP WITH TIME ZONE`
- **Constraints:** `UNIQUE (institution_id, campus_id, academic_year_id, name)`

---

### 4.3 Academic Catalogue vs. Course Offerings

```mermaid
classDiagram
    class Subject {
        +UUID id
        +UUID institution_id
        +UUID department_id
        +String code
        +String name
        +String description
    }
    class CourseOffering {
        +UUID id
        +UUID institution_id
        +UUID subject_id
        +UUID academic_term_id
        +UUID academic_group_id
        +UUID campus_id
        +UUID legacy_course_id
        +String status
    }
    class TeacherAssignment {
        +UUID id
        +UUID course_offering_id
        +UUID teacher_id
        +String role
        +Boolean is_primary
    }
    class StudentEnrollment {
        +UUID id
        +UUID course_offering_id
        +UUID student_id
        +String status
        +DateTime enrolled_at
    }
    Subject "1" <-- "many" CourseOffering : instantiates
    CourseOffering "1" <-- "many" TeacherAssignment : taught by
    CourseOffering "1" <-- "many" StudentEnrollment : attended by
```

#### `Subject` (Reusable Catalogue Definition)
The master course catalog entry owned by the institution.
- `id`: `UUID` (PK)
- `institution_id`: `UUID` (FK -> `institutions.id` ON DELETE CASCADE, Index)
- `department_id`: `UUID` (Nullable, FK -> `departments.id` ON DELETE SET NULL, Index)
- `code`: `VARCHAR(100)` (e.g., "CS101", "MATH-G10") — **Scoped to Institution!**
- `name`: `VARCHAR(255)` (e.g., "Introduction to Algorithms")
- `description`: `TEXT` (Nullable)
- `syllabus_template_id`: `UUID` (Nullable, pointer to master syllabus document)
- `is_active`: `BOOLEAN` (Default: `True`)
- `created_at`: `TIMESTAMP WITH TIME ZONE`
- `updated_at`: `TIMESTAMP WITH TIME ZONE`
- **Constraints:** `UNIQUE (institution_id, code)`

#### `CourseOffering` (Operational Delivery Instance)
The actual delivery of a subject to an academic group in a specific term.
- `id`: `UUID` (PK)
- `institution_id`: `UUID` (FK -> `institutions.id` ON DELETE CASCADE, Index)
- `subject_id`: `UUID` (FK -> `subjects.id` ON DELETE CASCADE, Index)
- `campus_id`: `UUID` (Nullable, FK -> `campuses.id` ON DELETE SET NULL, Index)
- `academic_term_id`: `UUID` (Nullable, FK -> `academic_terms.id` ON DELETE SET NULL, Index)
- `academic_group_id`: `UUID` (Nullable, FK -> `academic_groups.id` ON DELETE SET NULL, Index)
- `legacy_course_id`: `UUID` (Nullable, FK -> `courses.id` ON DELETE SET NULL, Unique Index, bridges existing engine)
- `section_name`: `VARCHAR(100)` (e.g., "Section B")
- `status`: `ENUM('scheduled', 'in_progress', 'completed', 'archived')` (Default: `'in_progress'`)
- `created_at`: `TIMESTAMP WITH TIME ZONE`
- `updated_at`: `TIMESTAMP WITH TIME ZONE`

#### `TeacherAssignment`
Multi-teacher, TA, and instructor assignments per course offering.
- `id`: `UUID` (PK)
- `course_offering_id`: `UUID` (FK -> `course_offerings.id` ON DELETE CASCADE, Index)
- `teacher_id`: `UUID` (FK -> `users.id` ON DELETE CASCADE, Index)
- `role`: `ENUM('primary_instructor', 'co_teacher', 'teaching_assistant', 'lab_instructor')` (Default: `'primary_instructor'`)
- `can_upload_lectures`: `BOOLEAN` (Default: `True`)
- `can_edit_syllabus`: `BOOLEAN` (Default: `True`)
- `can_grade_and_map`: `BOOLEAN` (Default: `True`)
- `assigned_at`: `TIMESTAMP WITH TIME ZONE` (Default: `NOW()`)
- **Constraints:** `UNIQUE (course_offering_id, teacher_id)`

#### `StudentEnrollment`
Formally enrolls a student into a course offering.
- `id`: `UUID` (PK)
- `course_offering_id`: `UUID` (FK -> `course_offerings.id` ON DELETE CASCADE, Index)
- `student_id`: `UUID` (FK -> `users.id` ON DELETE CASCADE, Index)
- `status`: `ENUM('enrolled', 'auditing', 'withdrawn', 'completed')` (Default: `'enrolled'`)
- `enrolled_at`: `TIMESTAMP WITH TIME ZONE` (Default: `NOW()`)
- `completed_at`: `TIMESTAMP WITH TIME ZONE` (Nullable)
- **Constraints:** `UNIQUE (course_offering_id, student_id)`

---

### 4.4 Membership, Invitations & Governance

#### `InstitutionMembership`
Connects global `User` entities to `Institution` entities with scoped privileges.
- `id`: `UUID` (PK)
- `institution_id`: `UUID` (FK -> `institutions.id` ON DELETE CASCADE, Index)
- `user_id`: `UUID` (FK -> `users.id` ON DELETE CASCADE, Index)
- `role`: `ENUM('institution_owner', 'institution_admin', 'academic_director', 'academic_coordinator', 'department_head', 'campus_admin', 'teacher', 'teaching_assistant', 'student')`
- `campus_id`: `UUID` (Nullable, FK -> `campuses.id` ON DELETE SET NULL, restricts membership to campus)
- `department_id`: `UUID` (Nullable, FK -> `departments.id` ON DELETE SET NULL, restricts to department)
- `status`: `ENUM('active', 'suspended', 'invited')` (Default: `'active'`)
- `member_number`: `VARCHAR(100)` (Student Roll No / Teacher ID / Employee ID)
- `joined_at`: `TIMESTAMP WITH TIME ZONE` (Default: `NOW()`)
- `created_at`: `TIMESTAMP WITH TIME ZONE`
- `updated_at`: `TIMESTAMP WITH TIME ZONE`
- **Constraints:** `UNIQUE (institution_id, user_id, role)`

#### `Invitation`
Manages tokenized email invitations for member onboarding.
- `id`: `UUID` (PK)
- `institution_id`: `UUID` (FK -> `institutions.id` ON DELETE CASCADE, Index)
- `email`: `VARCHAR(255)` (Indexed)
- `role`: `ENUM(...)` (The intended role upon acceptance)
- `campus_id`: `UUID` (Nullable)
- `department_id`: `UUID` (Nullable)
- `academic_group_id`: `UUID` (Nullable, for direct student class enrollment)
- `token_hash`: `VARCHAR(255)` (Unique, SHA-256 of invite secret)
- `status`: `ENUM('pending', 'accepted', 'revoked', 'expired')` (Default: `'pending'`)
- `expires_at`: `TIMESTAMP WITH TIME ZONE`
- `created_by`: `UUID` (FK -> `users.id` ON DELETE SET NULL)
- `created_at`: `TIMESTAMP WITH TIME ZONE`

#### `AuditLog`
Immutable compliance and security record of institutional changes.
- `id`: `UUID` (PK)
- `institution_id`: `UUID` (FK -> `institutions.id` ON DELETE CASCADE, Index)
- `user_id`: `UUID` (Nullable, FK -> `users.id` ON DELETE SET NULL, Index)
- `action`: `VARCHAR(100)` (e.g., `member.invite`, `offering.create`, `syllabus.override`)
- `resource_type`: `VARCHAR(100)` (e.g., `course_offering`, `institution_membership`)
- `resource_id`: `VARCHAR(100)`
- `changes`: `JSONB` (Previous state vs. new state)
- `ip_address`: `VARCHAR(50)`
- `created_at`: `TIMESTAMP WITH TIME ZONE` (Default: `NOW()`)

---

## 5. Bridging the Existing Course Model

To prevent any breaking change to the student experience or teacher recording pipelines:
1. `Course` remains the core table for `Lecture`, `Transcript`, `Note`, `SyllabusDocument`, `TopicMastery`, and `RAGChunk`.
2. `CourseOffering` holds a nullable foreign key `legacy_course_id -> courses.id`.
3. When a `CourseOffering` is provisioned:
   - A underlying `Course` record is instantiated.
   - Its `Course.name` is synced with `Subject.name`.
   - Its `Course.code` is prefixed with `institution_id` (e.g., `inst_<id>_<subject_code>_<section>`) to bypass the legacy global unique constraint.
   - Existing code paths querying `Course` continue to work without modification.
4. Future institutional views query `CourseOffering` joined with `Course`, providing institutional drill-down while keeping student engines intact.
