# Institutional Implementation Roadmap: Minutes Academic Intelligence Platform

**Date:** 13 November 2026  
**Document:** Phased Engineering Plan, Milestone Specifications, and Verification Criteria  
**Scope:** Step-by-Step Delivery Schedule for Multi-Institution Capabilities

---

## 1. Roadmap Architecture Overview

The transformation of Minutes into a multi-institution academic intelligence platform is structured into seven independently testable, non-breaking phases.

```mermaid
graph TD
    Phase1["Phase 1: Institutional Core & Multi-Tenancy Foundations"]
    Phase2["Phase 2: Campus & Flexible Academic Hierarchy"]
    Phase3["Phase 3: Academic Catalog, Course Offerings & Assignments"]
    Phase4["Phase 4: Member Onboarding, Invitations & Bulk CSV Engine"]
    Phase5["Phase 5: Academic Engine Integration & Tenant-Scoped Pipelines"]
    Phase6["Phase 6: Institutional Intelligence & Analytics Engine"]
    Phase7["Phase 7: Institutional Management Portal (Frontend)"]
    
    Phase1 --> Phase2
    Phase2 --> Phase3
    Phase3 --> Phase4
    Phase3 --> Phase5
    Phase4 --> Phase6
    Phase5 --> Phase6
    Phase6 --> Phase7
```

---

## 2. Phase Breakdown and Specifications

### Phase 1: Institutional Core & Multi-Tenancy Foundations
- **Objective:** Establish the tenant boundary, institutional settings, user memberships, and contextual authorization dependencies.
- **Dependencies:** Existing `User` model, `SessionLocal` database session.
- **Expected Models:**
  - `Institution`
  - `InstitutionSettings`
  - `InstitutionMembership`
- **Expected APIs:**
  - `POST /api/v1/institutions`
  - `GET /api/v1/institutions/{id}`
  - `PATCH /api/v1/institutions/{id}/settings`
  - `GET /api/v1/institutions/{id}/members/me`
- **Frontend Deliverables:** None (Backend foundation).
- **Security Requirements:**
  - Strict isolation: requests targeting `{institution_id}` require active membership.
  - Contextual FastAPI dependency: `require_institution_permission(perm)`.
- **Automated Tests:**
  - `test_institution_creation`: Validates slug uniqueness and settings provisioning.
  - `test_tenant_isolation_boundary`: Verifies member of Institution A receives 403 when requesting Institution B.
  - `test_user_multiple_memberships`: Validates one user holding memberships in two institutions with different roles.
- **Definition of Done:** Tenant boundaries enforced in backend; all unit tests pass with zero regression in existing test suite.

---

### Phase 2: Campus & Flexible Academic Hierarchy
- **Objective:** Support physical campuses, departments, academic years, terms, and configurable student cohorts (Grade / Section / Batch).
- **Dependencies:** Phase 1 (`Institution`).
- **Expected Models:**
  - `Campus`
  - `Department`
  - `AcademicProgramme`
  - `AcademicYear`
  - `AcademicTerm`
  - `AcademicGroup`
- **Expected APIs:**
  - `CRUD /api/v1/institutions/{id}/campuses`
  - `CRUD /api/v1/institutions/{id}/departments`
  - `CRUD /api/v1/institutions/{id}/academic-years`
  - `CRUD /api/v1/institutions/{id}/academic-terms`
  - `CRUD /api/v1/institutions/{id}/groups`
- **Frontend Deliverables:** None.
- **Security Requirements:**
  - Campus administrators constrained strictly to their assigned `campus_id`.
  - Department heads constrained to their `department_id`.
- **Automated Tests:**
  - `test_campus_scoping`: Verifies cross-campus permission denial.
  - `test_hierarchy_configuration`: Tests school (Grade/Section), coaching (Programme/Batch), and college (Year/Semester) configurations.
- **Definition of Done:** Full structural CRUD working and scoped to tenant and campus.

---

### Phase 3: Academic Catalog, Course Offerings & Assignments
- **Objective:** Separate master course definitions from time-bound course offerings; support multi-teacher assignments and student enrollments.
- **Dependencies:** Phase 2 (`AcademicGroup`, `AcademicTerm`), existing `Course` model.
- **Expected Models:**
  - `Subject` (Master catalogue)
  - `CourseOffering`
  - `TeacherAssignment`
  - `StudentEnrollment`
- **Expected APIs:**
  - `CRUD /api/v1/institutions/{id}/catalog/subjects`
  - `CRUD /api/v1/institutions/{id}/offerings`
  - `POST /api/v1/institutions/{id}/offerings/{id}/teachers`
  - `POST /api/v1/institutions/{id}/offerings/{id}/enroll`
- **Frontend Deliverables:** None.
- **Security Requirements:**
  - Course code uniqueness enforced per institution (`UNIQUE (institution_id, code)` on `subjects`), not globally.
  - Primary teacher, co-teachers, and TAs granted granular rights on offerings.
- **Automated Tests:**
  - `test_catalog_subject_creation`: Tests institution-scoped codes.
  - `test_offering_legacy_course_bridge`: Verifies automatic provisioning of backing `Course` record.
  - `test_multi_teacher_assignment`: Verifies primary teacher and TA permissions.
- **Definition of Done:** Course offerings successfully bridge to underlying `Course` records and serve enrolled students.

---

### Phase 4: Member Onboarding, Invitations & Bulk CSV Engine
- **Objective:** Tokenized email invitations, CSV dry-run validation, and batch account provisioning.
- **Dependencies:** Phase 1 (`InstitutionMembership`), Phase 3 (`CourseOffering`).
- **Expected Models:**
  - `Invitation`
  - `AuditLog`
- **Expected APIs:**
  - `POST /api/v1/institutions/{id}/invitations`
  - `POST /api/v1/invitations/accept`
  - `POST /api/v1/institutions/{id}/bulk-onboard/validate`
  - `POST /api/v1/institutions/{id}/bulk-onboard/execute`
- **Frontend Deliverables:** None.
- **Security Requirements:**
  - Invitation tokens stored as SHA-256 hashes (`token_hash`), expiring in 7 days.
  - Rate limiting on invitation dispatch.
  - CSV upload size limited to 10 MB; strict validation of email and cohort references.
- **Automated Tests:**
  - `test_invitation_lifecycle`: Create, accept, expire, and revoke tokens.
  - `test_bulk_csv_dry_run`: Validates error reporting without DB writes.
  - `test_duplicate_account_matching`: Existing user invited to new institution joins seamlessly without credential collisions.
- **Definition of Done:** Admins can onboard 1,000+ students via CSV with detailed error reporting.

---

### Phase 5: Academic Engine Integration & Tenant-Scoped Pipelines
- **Objective:** Connect institutional course offerings with lectures, notes, syllabus intelligence, question mappings, and topic mastery.
- **Dependencies:** Phase 3 (`CourseOffering`), existing academic AI services.
- **Expected Models:** Linking updates to `courses.institution_id`.
- **Expected APIs:**
  - Scoped lecture uploads under offerings.
  - Scoped note approval under offerings.
- **Frontend Deliverables:** None.
- **Security Requirements:**
  - File upload paths partitioned by institution and campus (`uploads/{institution_id}/{campus_id}/...`).
  - Background workers propagate `institution_id` in execution context.
- **Automated Tests:**
  - `test_lecture_upload_under_offering`: Tests audio upload and note generation within an institutional offering.
  - `test_mastery_isolation`: Verifies that student mastery in an offering is queryable by offering teachers.
- **Definition of Done:** End-to-end academic pipeline works seamlessly through institutional course offerings.

---

### Phase 6: Institutional Intelligence & Analytics Engine
- **Objective:** Cross-correlate what teachers taught against what students learned with privacy safeguards.
- **Dependencies:** Phase 5 (`TopicMastery`, `SyllabusAlignmentService`).
- **Expected APIs:**
  - `GET /api/v1/institutions/{id}/analytics/overview`
  - `GET /api/v1/institutions/{id}/analytics/coverage-vs-mastery`
  - `GET /api/v1/institutions/{id}/analytics/unassessed-topics`
  - `GET /api/v1/institutions/{id}/analytics/lagging-topics`
- **Frontend Deliverables:** None.
- **Security Requirements:**
  - **Privacy Enforcement:** Aggregate queries enforce $k \ge 5$ student threshold. Cohorts with $<5$ students return suppressed stats.
  - Private student artifacts (chats, bookmarks, personal plans) strictly excluded from analytics.
- **Automated Tests:**
  - `test_coverage_vs_mastery_analytics`: Tests calculation of taught vs mastered topics.
  - `test_k_anonymity_privacy_threshold`: Confirms small cohorts are suppressed from admin views.
- **Definition of Done:** Academic leaders can identify subjects and topics where teaching occurred but student understanding is lagging.

---

### Phase 7: Institutional Management Portal (Frontend)
- **Objective:** Build dedicated institutional portal in `audaxity_frontend` for school, coaching, and college administrators.
- **Dependencies:** Phases 1–6 REST APIs.
- **Frontend Deliverables:**
  - Route tree: `/institution/:slug/*`
  - Institutional Shell with navigation (Overview, Organisation, People, Academics, Intelligence).
  - Configurable terminology (displays "Grade" for schools, "Batch" for coaching, "Semester" for colleges).
  - Bulk CSV upload modal with live error dry-run table.
  - Interactive Coverage vs. Mastery intelligence heatmaps.
- **Security Requirements:**
  - Protected routes redirecting unauthorized users.
  - Visual distinction between institutional portal and personal student workspace.
- **Automated Tests:**
  - Frontend integration tests with React Testing Library / Playwright.
- **Definition of Done:** Full administrative experience live, intuitive, and responsive across desktop and tablet.
