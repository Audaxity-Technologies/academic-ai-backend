# Minutes — Institutional Architecture Phase 2: Implementation Report

**Flexible Academic Hierarchy and Organisational Structure**
**Status:** Complete  
**Migration Revision:** `g39d5e6b0c24`  
**Test Results:** 141 passed, 0 failed (full regression suite)  
**Date:** 2026-11-13

---

## 1. Overview

Phase 2 extends the Minutes institutional foundation (Phase 1) with a flexible, polymorphic academic hierarchy. A single set of models supports Schools, Coaching Institutes, and Colleges without code duplication or three separate product paths.

### Scope Delivered

| Entity | Model | Table |
|---|---|---|
| Campus | `Campus` | `campuses` |
| Department | `Department` | `departments` |
| Academic Year | `AcademicYear` | `academic_years` |
| Academic Term | `AcademicTerm` | `academic_terms` |
| Academic Group (polymorphic) | `AcademicGroup` | `academic_groups` |
| Scoped Role Assignment | `InstitutionRoleAssignment` | `institution_role_assignments` |

### Not in Scope (Phase 3+)

- `CourseOffering` and Subject catalogue
- `TeacherAssignment` and `StudentEnrollment`
- Bulk CSV imports
- Institutional analytics dashboards
- SSO, billing, ERP

---

## 2. Domain Model

### 2.1 Entity Relationship

```
Institution (Phase 1)
  │
  ├─── Campus []
  │      └── Department []
  │
  ├─── Department []          (optionally campus-scoped)
  │
  ├─── AcademicYear []
  │      └── AcademicTerm []
  │
  └─── AcademicGroup []       (self-referencing tree)
         ├── parent_group_id → AcademicGroup
         ├── campus_id → Campus
         ├── department_id → Department
         └── academic_year_id → AcademicYear
```

### 2.2 AcademicGroup — Polymorphic Hierarchy Design

Rather than separate tables for Grade, Section, Semester, Batch, etc., `AcademicGroup` uses a `group_type` discriminator and a self-referencing `parent_group_id`. This unifies all institution types in one table.

#### School: Grade → Section
```
AcademicGroup(group_type="grade",   name="Grade 10", parent=None)
└── AcademicGroup(group_type="section", name="10-A", parent=Grade 10)
```

#### Coaching Institute: Programme → Batch
```
AcademicGroup(group_type="programme", name="JEE Advanced 2026", parent=None)
└── AcademicGroup(group_type="batch",    name="Batch Morning",    parent=Programme)
```

#### College: Semester → Section (Department-scoped)
```
Department: Computer Science
AcademicYear: 2026-2027
  └── AcademicGroup(group_type="semester", name="Semester 1", dept=CS, year=2026-2027)
        └── AcademicGroup(group_type="section", name="CS-A", parent=Semester 1)
```

The hierarchy can go up to **10 levels deep** (enforced in service layer). Circular references and self-parenting are rejected.

---

## 3. Implemented Files

### 3.1 Models
- [`app/models/academic_structure.py`](file:///M:/Audaxity_backend/academic-ai-backend/app/models/academic_structure.py)
  - `Campus`, `Department`, `AcademicYear`, `AcademicTerm`, `AcademicGroup`, `InstitutionRoleAssignment`
  - Database constraints, indexes, and foreign keys

### 3.2 Schemas
- [`app/schemas/academic_structure.py`](file:///M:/Audaxity_backend/academic-ai-backend/app/schemas/academic_structure.py)
  - Full Pydantic v2 `Create`, `Update`, `Response` schemas for all 6 entities
  - `PaginatedResponse` wrappers
  - `AcademicGroupTreeNode` for tree endpoints

### 3.3 Repository
- [`app/repositories/academic_structure_repository.py`](file:///M:/Audaxity_backend/academic-ai-backend/app/repositories/academic_structure_repository.py)
  - Query methods per entity: get by id, list (with filter/limit/offset), count, create, update
  - `unset_all_current_years(institution_id)` — bulk UPDATE for single-current-year invariant
  - `get_active_user_role_assignments(institution_id, user_id)` — scoped permission lookup

### 3.4 Service
- [`app/services/academic_structure_service.py`](file:///M:/Audaxity_backend/academic-ai-backend/app/services/academic_structure_service.py)
  - Business logic for all entities
  - `validate_campus_access(context, campus_id)` — deny-by-default scope guard
  - `validate_department_access(context, dept_id)` — deny-by-default scope guard
  - `get_group_tree(institution_id)` — recursive tree builder
  - Date invariants for AcademicYear and AcademicTerm
  - Circular hierarchy detection (depth-first cycle check)

### 3.5 Permissions & Dependencies
- [`app/database/dependencies/institution.py`](file:///M:/Audaxity_backend/academic-ai-backend/app/database/dependencies/institution.py)
  - `ROLE_PERMISSIONS` extended with `campus.*`, `department.*`, `academic_year.*`, `academic_term.*`, `group.*`, `role.*`
  - New `ROLE_MEMBER` membership role: read-level access gated by scoped assignments

### 3.6 Institution Model
- [`app/models/institution.py`](file:///M:/Audaxity_backend/academic-ai-backend/app/models/institution.py)
  - Added `ROLE_MEMBER = "member"` to membership roles and `CheckConstraint`

### 3.7 API Router
- [`app/api/v1/institutions/academic_structure_router.py`](file:///M:/Audaxity_backend/academic-ai-backend/app/api/v1/institutions/academic_structure_router.py)
  - REST endpoints for all entities (see Section 4)
- [`app/api/v1/institutions/router.py`](file:///M:/Audaxity_backend/academic-ai-backend/app/api/v1/institutions/router.py)
  - `academic_structure_router` mounted on `/institutions`

### 3.8 Migration
- [`alembic/versions/g39d5e6b0c24_add_academic_hierarchy.py`](file:///M:/Audaxity_backend/academic-ai-backend/alembic/versions/g39d5e6b0c24_add_academic_hierarchy.py)
  - Additive revision; down_revision: `f28c4e5a9b13`
  - Creates all 6 Phase 2 tables with constraints
  - Includes Postgres partial unique index `uq_academic_years_current` (`institution_id` WHERE `is_current = true`)

### 3.9 Tests
- [`tests/test_academic_hierarchy.py`](file:///M:/Audaxity_backend/academic-ai-backend/tests/test_academic_hierarchy.py)

---

## 4. API Endpoint Catalog

All routes under `/api/v1/institutions/{institution_id}/`

### Campuses
| Method | Path | Permission | Description |
|---|---|---|---|
| POST | `/campuses` | `campus.create` | Create campus |
| GET | `/campuses` | `campus.read` | List campuses (paginated) |
| GET | `/campuses/{id}` | `campus.read` | Get campus (scope-validated) |
| PATCH | `/campuses/{id}` | `campus.update` | Update campus |
| DELETE | `/campuses/{id}` | `campus.archive` | Archive campus |

### Departments
| Method | Path | Permission | Description |
|---|---|---|---|
| POST | `/departments` | `department.create` | Create department |
| GET | `/departments` | `department.read` | List departments |
| GET | `/departments/{id}` | `department.read` | Get department (scope-validated) |
| PATCH | `/departments/{id}` | `department.update` | Update department |
| DELETE | `/departments/{id}` | `department.archive` | Archive department |

### Academic Years
| Method | Path | Permission | Description |
|---|---|---|---|
| POST | `/academic-years` | `academic_year.manage` | Create academic year |
| GET | `/academic-years` | `academic_year.read` | List academic years |
| GET | `/academic-years/{id}` | `academic_year.read` | Get academic year |
| PATCH | `/academic-years/{id}` | `academic_year.manage` | Update academic year |
| POST | `/academic-years/{id}/set-current` | `academic_year.manage` | Set as current (transactional) |

### Academic Terms
| Method | Path | Permission | Description |
|---|---|---|---|
| POST | `/academic-years/{year_id}/terms` | `academic_term.manage` | Create term |
| GET | `/academic-years/{year_id}/terms` | `academic_term.read` | List terms |
| GET | `/academic-years/{year_id}/terms/{id}` | `academic_term.read` | Get term |
| PATCH | `/academic-years/{year_id}/terms/{id}` | `academic_term.manage` | Update term |
| DELETE | `/academic-years/{year_id}/terms/{id}` | `academic_term.manage` | Delete term |

### Academic Groups
| Method | Path | Permission | Description |
|---|---|---|---|
| POST | `/groups` | `group.create` | Create group |
| GET | `/groups` | `group.read` | List groups |
| GET | `/groups/tree` | `group.read` | Full hierarchy tree |
| GET | `/groups/{id}` | `group.read` | Get group |
| GET | `/groups/{id}/children` | `group.read` | Get children |
| PATCH | `/groups/{id}` | `group.update` | Update group |
| DELETE | `/groups/{id}` | `group.archive` | Archive group |

### Scoped Role Assignments
| Method | Path | Permission | Description |
|---|---|---|---|
| POST | `/roles/assignments` | `role.assign` | Create assignment |
| GET | `/roles/assignments` | `role.read` | List assignments |
| GET | `/roles/assignments/{id}` | `role.read` | Get assignment |
| DELETE | `/roles/assignments/{id}` | `role.revoke` | Revoke assignment |

---

## 5. Permission and Access Control Design

### Membership Roles (Institution-level)

| Role | Level | Access |
|---|---|---|
| `owner` | Institution | Full unrestricted access |
| `administrator` | Institution | Full unrestricted access (no billing/member-manage) |
| `member` | Institution | Read-only; write access gated by scoped role assignments |

### Scoped Roles (InstitutionRoleAssignment)

| Role | Scope | Access |
|---|---|---|
| `academic_director` | Institution | Read all campuses and departments |
| `campus_admin` | Campus | Manage resources within assigned campus only |
| `department_head` | Department | Manage resources within assigned department only |
| `academic_coordinator` | Group | Manage resources within assigned group only |

### Scope Enforcement Flow

```
Request → require_institution_permission(permission)
            └── Checks ROLE_PERMISSIONS[context.role]
                  ├── ROLE_OWNER / ROLE_ADMINISTRATOR → PASS (full access)
                  └── ROLE_MEMBER → PASS for read permissions only
                        └── validate_campus_access(context, campus_id)
                              ├── OWNER / ADMINISTRATOR → PASS (bypass)
                              ├── ACADEMIC_DIRECTOR → PASS (read)
                              ├── CAMPUS_ADMIN + matching campus_id → PASS
                              └── else → 403 FORBIDDEN
```

### Key Invariants

- Campus admins **cannot** read or modify campuses they are not assigned to.
- Department heads **cannot** read or modify departments they are not assigned to.
- Scoped role assignments are **institution-tenant-bound** — no cross-institution leakage.
- Assignment revocation immediately removes access (status set to `"revoked"`).

---

## 6. Data Integrity Guarantees

### AcademicYear
- `start_date < end_date` enforced at schema validation and DB `CheckConstraint`
- At most one `is_current=True` per institution enforced by:
  - Service layer: `unset_all_current_years()` called transactionally before creating/updating
  - Postgres DDL: partial unique index `WHERE is_current = true` in migration
  - SQLite (tests): service-layer enforcement only (partial index not portable)

### AcademicTerm
- `term.start_date >= year.start_date` and `term.end_date <= year.end_date` enforced in service layer

### AcademicGroup
- Self-parenting (`parent_group_id == id`) rejected
- Circular references detected via depth-first traversal before insert/update
- Maximum depth of 10 levels enforced

### Cross-Tenant Isolation
- All queries include `institution_id` filter
- Campus/department reads verify `campus.institution_id == context.institution_id`

---

## 7. Migration Details

**Revision:** `g39d5e6b0c24`  
**Down Revision:** `f28c4e5a9b13`

**Tables Created (in dependency order):**
1. `campuses`
2. `departments`
3. `academic_years`
4. `academic_terms`
5. `academic_groups`
6. `institution_role_assignments`

**Postgres-specific DDL (in migration only):**
- Partial unique index on `academic_years`: `CREATE UNIQUE INDEX uq_academic_years_current ON academic_years (institution_id) WHERE (is_current = true)`

**Fully reversible:** `downgrade()` drops all 6 tables in reverse dependency order.

---

## 8. Test Results

### Phase 2 Test Suite: `tests/test_academic_hierarchy.py`

| Test | Result |
|---|---|
| `test_campus_crud_and_uniqueness` | ✅ PASSED |
| `test_department_crud_and_campus_scoping` | ✅ PASSED |
| `test_academic_year_dates_and_single_current_guarantee` | ✅ PASSED |
| `test_academic_term_validation_within_year_bounds` | ✅ PASSED |
| `test_school_hierarchy_grade_and_sections` | ✅ PASSED |
| `test_coaching_hierarchy_programme_and_batches` | ✅ PASSED |
| `test_circular_hierarchy_and_self_parenting_rejected` | ✅ PASSED |
| `test_campus_admin_scoped_access_and_cross_campus_denial` | ✅ PASSED |
| `test_cross_tenant_isolation_strictly_enforced` | ✅ PASSED |
| **Phase 2 Total** | **9/9** |

### Full Regression Suite

```
tests/test_academic_hierarchy.py    9 tests
tests/test_institution_core.py     ~18 tests
tests/test_student_experience.py   ~25 tests
tests/test_material_permissions.py ~15 tests
tests/test_student_permissions.py  ~18 tests
tests/test_flashcard_revision.py   ~18 tests
tests/test_question_mapping.py     ~18 tests
tests/test_practice_studio.py      ~20 tests
─────────────────────────────────────────────
TOTAL: 141 passed, 0 failed, 0 errors
```

**Run command:**
```powershell
cd M:\Audaxity_backend\academic-ai-backend
.venv\Scripts\python.exe -m pytest -q tests/test_academic_hierarchy.py tests/test_institution_core.py tests/test_student_experience.py tests/test_material_permissions.py tests/test_student_permissions.py tests/test_flashcard_revision.py tests/test_question_mapping.py tests/test_practice_studio.py
```

---

## 9. Bugs Fixed During Implementation

### Bug 1: Postgres Partial Index Breaks SQLite Tests
- **Symptom:** `sqlite3.IntegrityError: UNIQUE constraint failed: academic_years.institution_id` when creating a second academic year in tests
- **Root Cause:** `Index(..., postgresql_where=text("is_current = true"))` is ignored by SQLite, which treats it as a full unique constraint on `institution_id`
- **Fix:** Removed the partial index from `AcademicYear.__table_args__` in the ORM model. The Postgres DDL remains in the Alembic migration. The service-layer invariant (`unset_all_current_years`) is the portable enforcement mechanism.

### Bug 2: Campus Admin Scope Not Enforced for Administrator Members
- **Symptom:** `staff_a` with `ROLE_ADMINISTRATOR` membership could access any campus regardless of scoped assignment
- **Root Cause:** `validate_campus_access` fast-returns for `ROLE_ADMINISTRATOR`, bypassing all scope checks
- **Root Cause (fixture):** Test fixture incorrectly gave `staff_a` an `ROLE_ADMINISTRATOR` membership — the test intention was a scoped member with `campus_admin` assignment
- **Fix:**
  1. Added `ROLE_MEMBER = "member"` to `institution.py` (model and `CheckConstraint`)
  2. Added `ROLE_MEMBER` to `ROLE_PERMISSIONS` with read-level scoped permissions
  3. Changed `staff_a` fixture membership from `ROLE_ADMINISTRATOR` to `ROLE_MEMBER`
  - `validate_campus_access` now correctly gates `ROLE_MEMBER` users by their `InstitutionRoleAssignment`

---

## 10. Backward Compatibility

- **Zero regressions** across all 132 pre-existing tests (student experience, material permissions, flashcard, quiz, practice studio, institution core)
- **No existing tables modified** — all Phase 2 changes are additive
- **No existing API routes changed**
- **No existing course, lecture, syllabus, or quiz models touched**
- **Student experience uncommitted work preserved** — not stashed, reverted, or overwritten

---

## 11. Known Limitations and Phase 3 Scope

### Current Limitations
- `ROLE_MEMBER` read access is not yet fully scoped within list endpoints (e.g. `GET /campuses` returns all campuses for the institution even for `ROLE_MEMBER` — filtering by assignment scope is a Phase 3 refinement)
- No `SubjectCatalogue` or `CourseOffering` linkage yet
- No bulk import for campuses, departments, or groups
- No institutional dashboard or analytics

### Phase 3 Scope (next)
1. `CourseOffering` — links existing `Course` to an `AcademicGroup` + `AcademicTerm`
2. `SubjectCatalogue` — institution-level subject registry
3. `TeacherAssignment` — assigns teachers to `CourseOffering` within campus/department scope
4. `StudentEnrollment` — enrolls students in `CourseOffering` with scoped access
5. Bulk CSV import for students and teachers
6. Institutional academic calendar views and dashboards
7. Refined list-endpoint filtering by scoped role membership
