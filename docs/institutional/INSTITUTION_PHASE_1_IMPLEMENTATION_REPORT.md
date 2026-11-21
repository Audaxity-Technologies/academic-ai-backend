# Institutional Phase 1 Implementation Report: Minutes Core & Multi-Tenant Foundations

**Date:** 13 November 2026  
**Status:** Completed & Verified  
**Audaxity Technologies — Minutes Academic Intelligence Platform**

---

## 1. Executive Summary

Phase 1 of the Minutes Institutional Architecture has been successfully implemented and verified. This phase introduces the core multi-tenancy foundation:
- Root tenant modeling via `Institution`.
- Configurable terminology and operational flags via `InstitutionSettings`.
- Decoupled, multi-tenant role authorization via `InstitutionMembership`.
- Explicit, server-side tenant context validation via `X-Institution-Id` header (with RESTful path fallback).
- Contextual permission dependencies (`require_institution_permission`).
- Fully reversible, additive Alembic migration (`f28c4e5a9b13`).
- 100% test pass rate (14 new institutional test scenarios, 132 overall regression tests).
- Zero breaking changes to legacy courses, single-teacher pipelines, or active student experience workflows.

---

## 2. Implemented Models

All Phase 1 models are implemented in [`app/models/institution.py`](file:///M:/Audaxity_backend/academic-ai-backend/app/models/institution.py) and registered in [`app/models/__init__.py`](file:///M:/Audaxity_backend/academic-ai-backend/app/models/__init__.py):

### 2.1 `Institution` (`institutions` table)
- **`id`**: `UUID` (PK, default=uuid4)
- **`name`**: `VARCHAR(255)` (Non-blank, trimmed)
- **`slug`**: `VARCHAR(100)` (Unique, URL-safe, alphanumeric + hyphens)
- **`institution_type`**: `VARCHAR(50)` (Check constraint: `'school'`, `'coaching'`, `'college'`)
- **`description`**: `TEXT` (Nullable)
- **`status`**: `VARCHAR(20)` (Check constraint: `'active'`, `'suspended'`, `'archived'`, default=`'active'`)
- **`created_at`** / **`updated_at`**: `TIMESTAMP WITH TIME ZONE`
- **Relationships:**
  - `settings`: One-to-one with `InstitutionSettings` (`cascade="all, delete-orphan"`)
  - `memberships`: One-to-many with `InstitutionMembership` (`cascade="all, delete-orphan"`)

### 2.2 `InstitutionSettings` (`institution_settings` table)
- **`id`**: `UUID` (PK)
- **`institution_id`**: `UUID` (FK -> `institutions.id`, unique index, ondelete="CASCADE")
- **`hierarchy_config`**: `JSONB` (Stores segment-specific display terminology: `level_name`, `group_name`, `period_name`, `curriculum_name`)
- **`timezone`**: `VARCHAR(50)` (Default: `"UTC"`)
- **`language`**: `VARCHAR(20)` (Default: `"en"`)
- **`branding`**: `JSONB` (Optional logos, colors)
- **`features`**: `JSONB` (Feature toggles: `allow_ai_tutor`, `enable_pyq`)
- **`min_aggregation_size`**: `INTEGER` (Check constraint: `>= 1`, default: `5`, privacy threshold)
- **`created_at`** / **`updated_at`**: `TIMESTAMP WITH TIME ZONE`

### 2.3 `InstitutionMembership` (`institution_memberships` table)
- **`id`**: `UUID` (PK)
- **`institution_id`**: `UUID` (FK -> `institutions.id`, ondelete="CASCADE", indexed)
- **`user_id`**: `UUID` (FK -> `users.id`, ondelete="CASCADE", indexed)
- **`role`**: `VARCHAR(50)` (Check constraint: `'owner'`, `'administrator'`)
- **`status`**: `VARCHAR(20)` (Check constraint: `'active'`, `'suspended'`, `'invited'`, default=`'active'`)
- **`joined_at`**: `TIMESTAMP WITH TIME ZONE` (Default: `now()`)
- **`created_at`** / **`updated_at`**: `TIMESTAMP WITH TIME ZONE`
- **Constraints:** `UNIQUE (institution_id, user_id)` (prevents duplicate memberships for the same user in an institution)

---

## 3. Database Migration

- **Revision File:** [`alembic/versions/f28c4e5a9b13_add_institution_core.py`](file:///M:/Audaxity_backend/academic-ai-backend/alembic/versions/f28c4e5a9b13_add_institution_core.py)
- **Revises:** `e17b5a3c8d42` (Add flashcard decks)
- **Nature:** 100% Additive and reversible.
- **Operations in `upgrade()`:**
  - Creates table `institutions` with check constraints and unique index on `slug`.
  - Creates table `institution_settings` with unique constraint on `institution_id` and check constraint on `min_aggregation_size`.
  - Creates table `institution_memberships` with foreign keys to `institutions` and `users`, plus unique constraint `uq_institution_memberships_user`.
- **Operations in `downgrade()`:**
  - Drops indexes and tables in reverse dependency order (`institution_memberships` -> `institution_settings` -> `institutions`).
  - Leaves all legacy tables (`users`, `courses`, `lectures`, `notes`, `practice_exams`, `topic_mastery`, `academic_contexts`) completely untouched.

---

## 4. API Endpoints Implemented

Mounted on `/api/v1/institutions` in [`app/api/v1/institutions/router.py`](file:///M:/Audaxity_backend/academic-ai-backend/app/api/v1/institutions/router.py):

| HTTP Method | Route | Description | Auth & Permission Required | Status Code |
| :--- | :--- | :--- | :--- | :---: |
| **`POST`** | `/api/v1/institutions` | Atomically creates institution, settings, and owner membership | Authenticated `User` | `201 Created` |
| **`GET`** | `/api/v1/institutions` | Lists institutions where caller has an active membership | Authenticated `User` | `200 OK` |
| **`GET`** | `/api/v1/institutions/{institution_id}` | Retrieves institution details and settings | `institution.read` | `200 OK` |
| **`PATCH`** | `/api/v1/institutions/{institution_id}` | Updates institution basic profile (name, description) | `institution.update` | `200 OK` |
| **`GET`** | `/api/v1/institutions/{institution_id}/settings` | Retrieves institution configuration settings | `institution.settings.read` | `200 OK` |
| **`PATCH`** | `/api/v1/institutions/{institution_id}/settings` | Updates configuration (hierarchy, timezone, min aggregation) | `institution.settings.update` | `200 OK` |

---

## 5. Tenant Context & Validation Architecture

Implemented in [`app/database/dependencies/institution.py`](file:///M:/Audaxity_backend/academic-ai-backend/app/database/dependencies/institution.py):

```mermaid
sequenceDiagram
    participant Client
    participant Auth as get_current_user
    participant Tenant as get_tenant_context
    participant Perm as require_institution_permission
    participant Handler as Route Handler

    Client->>Auth: Bearer JWT Token
    Auth-->>Tenant: Validated User
    Client->>Tenant: X-Institution-Id Header / Path Param
    Tenant->>Tenant: Verify Institution Exists & Status == active
    Tenant->>Tenant: Verify User Membership Exists & Status == active
    Tenant-->>Perm: Injects TenantContext
    Perm->>Perm: Check Role Permissions (owner, administrator)
    Perm-->>Handler: Authorized TenantContext
    Handler-->>Client: 200 OK / 201 Created
```

### Context Invariants
1. **No Stale JWT Claims:** Institutional roles are dynamically looked up from the database per request, ensuring instant revocation if a membership is suspended.
2. **Deterministic Resolution:** Looks first for `X-Institution-Id` header, then falls back to `institution_id` path parameter.
3. **Information Leakage Prevention:** Unauthorized users receive generic `403 Forbidden` (`"Access denied: not an active member of this institution"`). Non-existent institutions return `404 Not Found`.

---

## 6. Permission Matrix & Enforcement

Phase 1 establishes a clean, role-to-permission mapping:

| Permission | `owner` Role | `administrator` Role |
| :--- | :---: | :---: |
| `institution.read` | ✅ | ✅ |
| `institution.update` | ✅ | ✅ |
| `institution.settings.read` | ✅ | ✅ |
| `institution.settings.update` | ✅ | ✅ |
| `institution.members.read` | ✅ | ✅ |
| `institution.members.manage` | ✅ | ❌ |

---

## 7. Test Results & Verification

All automated tests executed cleanly against the test suite:

### 7.1 New Institutional Tests ([`tests/test_institution_core.py`](file:///M:/Audaxity_backend/academic-ai-backend/tests/test_institution_core.py))
- `test_create_institution_school_atomic`: **PASSED** (Atomic creation with school terminology).
- `test_create_institution_coaching_terminology`: **PASSED** (Programme/Batch terminology defaults).
- `test_create_institution_college_terminology`: **PASSED** (Year/Semester terminology defaults).
- `test_duplicate_slug_rejected`: **PASSED** (409 Conflict on collision).
- `test_invalid_institution_type_rejected`: **PASSED** (422 on invalid segment).
- `test_user_can_belong_to_multiple_institutions_with_different_roles`: **PASSED** (User A is owner of Inst 1, admin of Inst 2).
- `test_tenant_isolation_denies_cross_institution_access`: **PASSED** (User A denied access to Inst B; User B denied access to Inst A).
- `test_inactive_and_suspended_memberships_rejected`: **PASSED** (Suspended memberships receive 403 Forbidden).
- `test_tenant_context_resolution_and_validation`: **PASSED** (Header & path fallback, 400 for bad UUIDs, 404 for missing orgs).
- `test_update_institution_settings_and_profile`: **PASSED** (Settings update validated and persisted).
- `test_atomic_rollback_on_creation_conflict`: **PASSED** (Zero orphaned rows on duplicate slug failure).
- `test_duplicate_membership_in_same_institution_prevented`: **PASSED** (Database uniqueness constraint enforced).
- `test_list_institutions_pagination`: **PASSED** (Correct limit/offset behavior).
- `test_missing_tenant_context_identifier_rejected`: **PASSED** (400 Bad Request when tenant context missing).

**Institutional Core Test Summary: 14 passed in 3.57s.**

### 7.2 Full Regression Test Suite
Executed across existing modules (`test_student_experience.py`, `test_material_permissions.py`, `test_student_permissions.py`, `test_flashcard_revision.py`, `test_question_mapping.py`, `test_practice_studio.py`):
**Total: 132 passed, 0 failed in 7.81s.**

---

## 8. Backward Compatibility Verification

1. **Global `User` Model Unchanged:** `User.role` remains intact. Legacy authentication continues to issue standard JWTs.
2. **Existing Courses Unaltered:** `courses` table and single-teacher queries (`CourseService.get_course_for_user`) run without modification.
3. **Student Experience Uninterrupted:** Active work on `academic_contexts`, `student_profile`, `topic_mastery`, and notes library passed all tests without conflicts.
4. **Independent Teacher Workflows:** Teachers without institutional affiliation can continue creating and managing individual courses.

---

## 9. Remaining Limitations & Phase 2 Dependencies

### Phase 1 In-Scope Boundaries
- Multi-tenancy isolation in Phase 1 applies to the **new institutional core APIs** (`/api/v1/institutions/*`).
- Existing `/api/v1/courses`, `/api/v1/lectures`, and `/api/v1/notes` endpoints continue operating on course-level ownership until Phase 3 and Phase 5 wrap them under `CourseOffering`.

### Phase 2 Dependencies
Phase 2 will build upon this foundation to introduce:
1. `Campus` model (scoped to `institution_id`).
2. `Department` model (scoped to `campus_id` or `institution_id`).
3. `AcademicProgramme`, `AcademicYear`, `AcademicTerm`, and `AcademicGroup` models.
4. Campus-scoped and department-scoped administrative roles (`campus_admin`, `department_head`, `academic_coordinator`).
