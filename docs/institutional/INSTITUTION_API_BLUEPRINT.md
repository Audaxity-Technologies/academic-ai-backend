# Institutional API Blueprint: Minutes Academic Intelligence Platform

**Date:** 13 November 2026  
**Document:** REST API Specifications, Schema Contracts, and Request/Response Blueprints  
**Scope:** Complete Institutional Endpoint Suite conforming to Minutes API Standards

---

## 1. API Architecture Conventions

All institutional endpoints adhere strictly to the established conventions of `academic-ai-backend`:
- **Prefix:** `/api/v1/institutions`
- **Authentication:** `Authorization: Bearer <jwt_access_token>`
- **Tenant Context:** Captured via path parameter `{institution_id}` and verified against `X-Institution-Id` header.
- **Pagination Format:** Standard query parameters `limit` (default: 20, max: 100) and `offset` (default: 0).
- **Standard Paginated Response Envelope:**
  ```json
  {
    "items": [...],
    "total": 142,
    "limit": 20,
    "offset": 0
  }
  ```
- **Error Standard:** Standard RFC 7807 / FastAPI problem payloads with explicit error codes:
  ```json
  {
    "detail": "Course offering code already exists in this academic term",
    "code": "OFFERING_CODE_CONFLICT"
  }
  ```

---

## 2. API Endpoint Groups

```mermaid
graph LR
    subgraph Institutional API Suite
        A["1. Institution Core"] --> B["2. Campuses & Departments"]
        B --> C["3. Academic Structure"]
        C --> D["4. Catalog & Subjects"]
        D --> E["5. Offerings & Rosters"]
        E --> F["6. Onboarding & Invites"]
        F --> G["7. Intelligence & Analytics"]
        G --> H["8. Governance & Auditing"]
    end
```

---

### Group 1: Institution Core & Configuration

#### `POST /api/v1/institutions`
Create a new educational institution (Tenant root).
- **Authorization:** `PlatformSuperAdmin`
- **Request Body (`InstitutionCreate`):**
  ```json
  {
    "slug": "springfield-high",
    "name": "Springfield High School",
    "institution_type": "school",
    "website": "https://springfield.edu",
    "owner_email": "principal.skinner@springfield.edu",
    "owner_full_name": "Seymour Skinner",
    "owner_password": "SecurePassword123!"
  }
  ```
- **Response:** `201 Created` (`InstitutionResponse`)

#### `GET /api/v1/institutions/{institution_id}`
Retrieve institution profile and active settings.
- **Authorization:** Any active member of `{institution_id}`
- **Response:** `200 OK`
  ```json
  {
    "id": "7b89f81a-4d2b-4d43-98db-c83758b29f01",
    "slug": "springfield-high",
    "name": "Springfield High School",
    "institution_type": "school",
    "website": "https://springfield.edu",
    "is_active": true,
    "settings": {
      "hierarchy_config": {
        "level_name": "Grade",
        "group_name": "Section",
        "period_name": "Term"
      },
      "min_aggregation_size": 5,
      "allow_student_ai_conversations": true
    }
  }
  ```

#### `PATCH /api/v1/institutions/{institution_id}/settings`
Update institution settings, hierarchy terminology, or privacy thresholds.
- **Authorization:** `InstitutionOwner`, `InstitutionAdmin`
- **Request Body (`InstitutionSettingsUpdate`):**
  ```json
  {
    "min_aggregation_size": 7,
    "hierarchy_config": {
      "level_name": "Year Group",
      "group_name": "House",
      "period_name": "Trimester"
    }
  }
  ```
- **Response:** `200 OK`

---

### Group 2: Campuses & Departments

#### `GET /api/v1/institutions/{institution_id}/campuses`
List all campuses for an institution.
- **Query Params:** `is_active: bool = True`, `limit: int = 20`, `offset: int = 0`
- **Authorization:** Active member of `{institution_id}`
- **Response:** `200 OK` (`PaginatedCampuses`)

#### `POST /api/v1/institutions/{institution_id}/campuses`
Create a new campus branch.
- **Authorization:** `InstitutionOwner`, `InstitutionAdmin`
- **Request Body:**
  ```json
  {
    "name": "North Campus",
    "code": "NC-01",
    "address": "42 Evergreen Terrace, Springfield",
    "timezone": "America/New_York"
  }
  ```
- **Response:** `201 Created`

#### `POST /api/v1/institutions/{institution_id}/departments`
Create an academic department.
- **Authorization:** `InstitutionOwner`, `InstitutionAdmin`, `AcademicDirector`
- **Request Body:**
  ```json
  {
    "name": "Department of Physics",
    "code": "PHYS",
    "campus_id": "8c12a83e-..." 
  }
  ```
- **Response:** `201 Created`

---

### Group 3: Academic Calendar & Cohorts

#### `POST /api/v1/institutions/{institution_id}/academic-years`
Create an academic year (e.g. 2026-2027).
- **Authorization:** `InstitutionAdmin`, `AcademicDirector`
- **Request Body:**
  ```json
  {
    "name": "2026-2027",
    "start_date": "2026-08-01",
    "end_date": "2027-05-31",
    "is_current": true
  }
  ```
- **Response:** `201 Created`

#### `POST /api/v1/institutions/{institution_id}/academic-terms`
Create an academic term / semester / cycle within a year.
- **Authorization:** `InstitutionAdmin`, `AcademicDirector`
- **Request Body:**
  ```json
  {
    "academic_year_id": "3f4219a1-...",
    "name": "Fall Semester 2026",
    "start_date": "2026-08-15",
    "end_date": "2026-12-20"
  }
  ```
- **Response:** `201 Created`

#### `POST /api/v1/institutions/{institution_id}/groups`
Create a cohort / section / batch (`AcademicGroup`).
- **Authorization:** `InstitutionAdmin`, `AcademicDirector`, `CampusAdmin`
- **Request Body:**
  ```json
  {
    "campus_id": "8c12a83e-...",
    "academic_year_id": "3f4219a1-...",
    "programme_id": "4e72b112-...",
    "name": "Section B",
    "capacity": 40
  }
  ```
- **Response:** `201 Created`

---

### Group 4: Master Catalogue & Subjects

#### `GET /api/v1/institutions/{institution_id}/catalog/subjects`
List subjects in the reusable course catalogue.
- **Query Params:** `department_id`, `search`, `limit`, `offset`
- **Authorization:** Active member of `{institution_id}`
- **Response:** `200 OK`

#### `POST /api/v1/institutions/{institution_id}/catalog/subjects`
Add a new reusable subject to the catalogue.
- **Authorization:** `AcademicDirector`, `DepartmentHead` (own dept)
- **Request Body:**
  ```json
  {
    "department_id": "8c12a83e-...",
    "code": "CS-201",
    "name": "Data Structures & Algorithms",
    "description": "Fundamental concepts in abstract data types, trees, and graphs."
  }
  ```
- **Response:** `201 Created`

---

### Group 5: Course Offerings & Rosters

#### `POST /api/v1/institutions/{institution_id}/offerings`
Create an operational delivery instance of a catalogue subject.
- **Authorization:** `AcademicDirector`, `DepartmentHead`, `CampusAdmin`, `AcademicCoordinator`
- **Request Body (`CourseOfferingCreate`):**
  ```json
  {
    "subject_id": "993a4b12-...",
    "campus_id": "8c12a83e-...",
    "academic_term_id": "3f4219a1-...",
    "academic_group_id": "1182cf91-...",
    "section_name": "Section B",
    "primary_teacher_id": "552a1b90-..."
  }
  ```
- **Behavior:**
  1. Validates foreign keys belong to `{institution_id}`.
  2. Provisions backing `Course` record for the core academic engine.
  3. Creates `TeacherAssignment` for `primary_teacher_id`.
  4. Returns combined offering response.
- **Response:** `201 Created` (`CourseOfferingResponse`)

#### `POST /api/v1/institutions/{institution_id}/offerings/{offering_id}/teachers`
Assign an instructor or TA to a course offering.
- **Authorization:** `AcademicDirector`, `DepartmentHead`, `CampusAdmin`
- **Request Body:**
  ```json
  {
    "teacher_id": "552a1b90-...",
    "role": "co_teacher",
    "can_upload_lectures": true,
    "can_edit_syllabus": false,
    "can_grade_and_map": true
  }
  ```
- **Response:** `201 Created`

#### `POST /api/v1/institutions/{institution_id}/offerings/{offering_id}/enroll`
Enroll a student into a course offering.
- **Authorization:** `AcademicCoordinator`, `CampusAdmin`, `Teacher` (assigned)
- **Request Body:**
  ```json
  {
    "student_id": "11928374-...",
    "status": "enrolled"
  }
  ```
- **Response:** `200 OK`

---

### Group 6: Member Onboarding & Bulk CSV Import

#### `POST /api/v1/institutions/{institution_id}/invitations`
Send a single invitation to join an institution.
- **Authorization:** `InstitutionAdmin`, `CampusAdmin`
- **Request Body:**
  ```json
  {
    "email": "teacher.hopper@example.edu",
    "role": "teacher",
    "campus_id": "8c12a83e-...",
    "department_id": "1182cf91-..."
  }
  ```
- **Response:** `201 Created`

#### `POST /api/v1/institutions/{institution_id}/bulk-onboard/validate`
Dry-run CSV validation for bulk member onboarding.
- **Authorization:** `InstitutionAdmin`, `CampusAdmin`
- **Form Data:** `file: UploadFile (CSV)`, `role: Enum('student', 'teacher')`
- **Behavior:** Parses CSV, checks for duplicate emails, validates required columns, tests campus/group IDs, verifies existing account matches. Performs **zero database writes**.
- **Response:** `200 OK`
  ```json
  {
    "valid": false,
    "total_rows": 120,
    "valid_rows": 118,
    "error_rows": 2,
    "errors": [
      { "row": 14, "email": "invalid-email", "reason": "Malformed email address" },
      { "row": 45, "email": "clark@kent.com", "reason": "AcademicGroup 'Batch-Z' does not exist" }
    ],
    "existing_accounts_matched": 42,
    "new_accounts_to_create": 76
  }
  ```

#### `POST /api/v1/institutions/{institution_id}/bulk-onboard/execute`
Execute validated bulk onboarding batch.
- **Authorization:** `InstitutionAdmin`, `CampusAdmin`
- **Form Data:** `file: UploadFile (CSV)`, `role: Enum('student', 'teacher')`, `skip_errors: bool = True`
- **Response:** `200 OK`
  ```json
  {
    "imported_count": 118,
    "skipped_count": 2,
    "invitations_dispatched": 118
  }
  ```

---

### Group 7: Institutional Intelligence & Analytics

#### `GET /api/v1/institutions/{institution_id}/analytics/overview`
High-level operational stats for the institution.
- **Authorization:** `InstitutionOwner`, `InstitutionAdmin`, `AcademicDirector`
- **Response:** `200 OK`
  ```json
  {
    "total_campuses": 3,
    "total_departments": 8,
    "total_teachers": 64,
    "total_students": 1420,
    "active_offerings": 112,
    "overall_syllabus_coverage_pct": 74.2,
    "average_demonstrated_mastery_pct": 68.5
  }
  ```

#### `GET /api/v1/institutions/{institution_id}/analytics/coverage-vs-mastery`
The core intelligence report: cross-correlates what teachers taught against what students learned.
- **Query Params:** `campus_id`, `department_id`, `academic_term_id`
- **Authorization:** `AcademicDirector`, `DepartmentHead`, `AcademicCoordinator`
- **Response:** `200 OK`
  ```json
  {
    "offerings": [
      {
        "offering_id": "3391b1a2-...",
        "subject_name": "Grade 10 Mathematics",
        "section_name": "Section B",
        "teacher_name": "Mr. Harrison",
        "topics_taught_count": 28,
        "topics_mastered_count": 19,
        "lagging_topics": [
          {
            "topic_id": "881a7b21-...",
            "topic_title": "Quadratic Equations - Factorisation",
            "teaching_coverage_pct": 100.0,
            "student_mastery_pct": 41.2,
            "assessed_students_count": 34,
            "evidence_status": "high_coverage_low_mastery"
          }
        ]
      }
    ]
  }
  ```

#### `GET /api/v1/institutions/{institution_id}/analytics/unassessed-topics`
Highlights topics that teachers have covered in lectures but have zero or insufficient student assessment evidence.
- **Authorization:** `AcademicDirector`, `DepartmentHead`, `Teacher` (assigned)
- **Response:** `200 OK`

---

### Group 8: Audit Logs & Compliance

#### `GET /api/v1/institutions/{institution_id}/audit-logs`
Retrieve tamper-evident audit history of administrative operations.
- **Query Params:** `action`, `user_id`, `start_date`, `end_date`, `limit`, `offset`
- **Authorization:** `InstitutionOwner`, `InstitutionAdmin`
- **Response:** `200 OK` (`PaginatedAuditLogs`)
