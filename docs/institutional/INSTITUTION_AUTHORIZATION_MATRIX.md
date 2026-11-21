# Institutional Authorization Matrix: Minutes Academic Intelligence Platform

**Date:** 13 November 2026  
**Document:** Security Boundaries, Scoped Roles, and Permission Matrix  
**Scope:** Access Control across Platform, Institution, Campus, Department, and Course Offering

---

## 1. Role Hierarchy and Scoping Model

Authorization in Minutes is **strictly context-aware**. Privileges are determined by an individual's `InstitutionMembership` within a specific active institution, optionally constrained by `Campus` or `Department` scopes.

```mermaid
graph TD
    PlatformSuperAdmin["Platform Super Admin (Cross-Tenant Infrastructure)"]
    
    subgraph Institution Scope
        InstitutionOwner["Institution Owner (Legal & Billing)"]
        InstitutionAdmin["Institution Administrator (Ops & Security)"]
        AcademicDirector["Academic Director (Curriculum & Intelligence)"]
    end
    
    subgraph Scoped Administrative Roles
        CampusAdmin["Campus Administrator (Campus Scoped)"]
        DepartmentHead["Department Head (Dept Scoped)"]
        AcademicCoordinator["Academic Coordinator (Programme/Year Scoped)"]
    end
    
    subgraph Instructional Roles
        Teacher["Teacher (Offering Scoped)"]
        TeachingAssistant["Teaching Assistant (Offering Scoped)"]
    end
    
    subgraph Learner Scope
        Student["Student (Enrolled Learner)"]
    end
    
    PlatformSuperAdmin -.-> InstitutionOwner
    InstitutionOwner --> InstitutionAdmin
    InstitutionAdmin --> AcademicDirector
    AcademicDirector --> CampusAdmin
    AcademicDirector --> DepartmentHead
    AcademicDirector --> AcademicCoordinator
    CampusAdmin --> Teacher
    DepartmentHead --> Teacher
    AcademicCoordinator --> Teacher
    Teacher --> TeachingAssistant
    TeachingAssistant --> Student
```

### 1.1 Scope Definitions

| Scope | Description | Associated Entity |
| :--- | :--- | :--- |
| **Platform Scope** | Global system administration across all institutions. | None (Global flag on User) |
| **Institution Scope** | Broad control across all campuses and departments of a tenant. | `institution_id` (`campus_id = NULL`) |
| **Campus Scope** | Administrative control confined to a specific branch/campus. | `institution_id` + `campus_id` |
| **Department Scope**| Academic control confined to a specific discipline/faculty. | `institution_id` + `department_id` |
| **Offering Scope** | Pedagogical control confined to assigned course deliveries. | `course_offering_id` via `TeacherAssignment` |
| **Personal Scope** | Strict private ownership of individual learning artifacts. | `user_id` (JWT Subject) |

---

## 2. Institutional Roles Justification

1. **Platform Super Admin:** Internal Audaxity operators. Manages tenant creation, platform health, and global infrastructure. Cannot inspect private institution student data.
2. **Institution Owner:** Chief executive, trustee, or school principal. Holds root ownership, manages billing, and delegates administration.
3. **Institution Administrator:** IT / Operations administrator. Manages user provisioning, campus configuration, bulk onboarding, and system settings.
4. **Academic Director:** Dean of Academics, Head of Curriculum, or Academic Director. Oversees curriculum compliance, master syllabus standards, and institutional analytics.
5. **Campus Administrator:** Principal of a school branch or director of a coaching center. Manages local staff, local student cohorts, and facility logistics.
6. **Department Head:** Academic chair of a college department or head of school subject faculty (e.g., Head of Sciences). Owns department catalog subjects and teacher allocations.
7. **Academic Coordinator:** Year-coordinator or batch-in-charge. Monitors syllabus completion timelines and schedules course offerings.
8. **Teacher:** Assigned faculty member. Delivers lectures, uploads transcripts, reviews AI-generated notes, maps questions, and inspects aggregated student mastery for assigned sections.
9. **Teaching Assistant:** Supports faculty. Assesses student questions, provides tutorial assistance, and reviews note drafts. Cannot archive courses or override syllabus versions.
10. **Student:** Enrolled learner. Accesses approved course notes, generates personal practice quizzes, queries AI tutor, tracks own mastery, and plans study schedules.

---

## 3. Comprehensive Permission Matrix

| Functional Area | Operation | Platform Admin | Inst. Owner | Inst. Admin | Academic Director | Campus Admin | Dept Head | Academic Coord. | Teacher (Assigned) | Teaching Asst. | Student (Enrolled) |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Institution Management** | Create / Delete Institution | ✅ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ |
| | Update Settings & Branding | ❌ | ✅ | ✅ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ |
| | View Billing & Subscription | ❌ | ✅ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ |
| **Campus & Departments**| Create / Manage Campuses | ❌ | ✅ | ✅ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ |
| | Manage Assigned Campus | ❌ | ✅ | ✅ | ❌ | ✅ (Own) | ❌ | ❌ | ❌ | ❌ | ❌ |
| | Create / Manage Departments | ❌ | ✅ | ✅ | ✅ | ❌ | ✅ (Own) | ❌ | ❌ | ❌ | ❌ |
| **User & Membership** | Invite Admins & Directors | ❌ | ✅ | ✅ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ |
| | Bulk CSV Onboard Teachers | ❌ | ✅ | ✅ | ❌ | ✅ (Own) | ✅ (Own) | ❌ | ❌ | ❌ | ❌ |
| | Bulk CSV Onboard Students | ❌ | ✅ | ✅ | ❌ | ✅ (Own) | ✅ (Own) | ✅ (Own) | ❌ | ❌ | ❌ |
| | Suspend / Revoke Membership | ❌ | ✅ | ✅ | ❌ | ✅ (Own) | ❌ | ❌ | ❌ | ❌ | ❌ |
| **Academic Catalog** | Create Catalog Subjects | ❌ | ✅ | ✅ | ✅ | ❌ | ✅ (Own) | ❌ | ❌ | ❌ | ❌ |
| | Define Master Syllabi | ❌ | ✅ | ❌ | ✅ | ❌ | ✅ (Own) | ❌ | ❌ | ❌ | ❌ |
| | Configure Academic Calendar| ❌ | ✅ | ✅ | ✅ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ |
| **Course Offerings** | Create Course Offerings | ❌ | ✅ | ✅ | ✅ | ✅ (Own) | ✅ (Own) | ✅ (Own) | ❌ | ❌ | ❌ |
| | Assign Teachers to Offering| ❌ | ✅ | ✅ | ✅ | ✅ (Own) | ✅ (Own) | ✅ (Own) | ❌ | ❌ | ❌ |
| | Enroll Students to Offering | ❌ | ✅ | ✅ | ✅ | ✅ (Own) | ✅ (Own) | ✅ (Own) | ✅ (Own) | ❌ | ❌ |
| **Pedagogical Operations**| Upload Audio / Transcripts | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ✅ (Own) | ✅ (Own) | ❌ |
| | Approve / Reject Notes | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ✅ (Own) | ❌ | ❌ |
| | Override Topic Alignments | ❌ | ❌ | ❌ | ✅ | ❌ | ✅ (Own) | ❌ | ✅ (Own) | ❌ | ❌ |
| | View Approved Notes | ❌ | ✅ | ✅ | ✅ | ✅ (Own) | ✅ (Own) | ✅ (Own) | ✅ (Own) | ✅ (Own) | ✅ (Enrolled)|
| | View Draft / Rejected Notes| ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ✅ (Own) | ✅ (Own) | ❌ |
| **Mastery & Intelligence**| View Offering Coverage | ❌ | ✅ | ✅ | ✅ | ✅ (Own) | ✅ (Own) | ✅ (Own) | ✅ (Own) | ✅ (Own) | ❌ |
| | View Offering Mastery Dist. | ❌ | ✅ | ✅ | ✅ | ✅ (Own) | ✅ (Own) | ✅ (Own) | ✅ (Own) | ✅ (Own) | ❌ |
| | View Individual Topic Mastery| ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ✅ (Enrolled)|❌ | ✅ (Self) |
| **Privacy Invariants** | Read Student AI Tutor Chats | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ✅ (Self) |
| | Read Student Bookmarks | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ✅ (Self) |
| | Read Student Study Plans | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ✅ (Self) |
| **Security & Compliance** | View Institutional Audit Logs| ❌ | ✅ | ✅ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ |

---

## 4. Crucial Security Rules and Invariants

### 4.1 Strict Protection of Personal Learning Interactions
> [!IMPORTANT]
> **No institutional administrator, campus director, department head, or teacher is permitted to read an individual student's AI tutor conversations, private bookmarks, personal flashcard decks, or personal study plans.**
- AI tutoring and self-directed practice are safe spaces for students to make mistakes, ask foundational questions, and build confidence. Exposing raw student conversations to administrators creates severe chilling effects and violates learner privacy.
- Aggregated insights (e.g., "38% of students in Section B struggled with Dynamic Programming when chatting with the tutor") are permitted **only** when the group size meets the minimum $k \ge 5$ privacy threshold and no verbatim transcripts are exposed.

### 4.2 Cross-Campus and Cross-Department Boundaries
- A `CampusAdministrator` at **North Campus** attempting to query course offerings, teacher rosters, or lecture coverage at **South Campus** must receive an immediate `403 Forbidden`.
- A `DepartmentHead` of **Computer Science** cannot reassign teachers or modify subject catalogs within the **Electrical Engineering** department.

### 4.3 Draft Note Isolation
- Notes generated from lectures carry status `draft`, `approved`, or `rejected`.
- Students must only receive notes where `status = 'approved'`. Draft notes are visible solely to assigned instructors and teaching assistants.

---

## 5. Concrete Authorization Scenarios

### Scenario A: Campus Admin Attempts Cross-Campus Access
- **Actor:** Campus Administrator at "North Campus" (`campus_id = 1111...`).
- **Action:** `GET /api/v1/institutions/{inst_id}/offerings?campus_id=2222...` (South Campus).
- **Backend Evaluation:**
  1. `get_current_tenant_membership` retrieves actor's membership.
  2. Actor's membership has `role = 'campus_admin'` and `campus_id = 1111...`.
  3. Requested resource filters by `campus_id = 2222...`.
  4. Scope check detects `actor.campus_id != requested_campus_id`.
- **Result:** **`403 Forbidden`** (`"You do not have administrative privileges for South Campus"`).

### Scenario B: Administrator Attempts to Read Student AI Tutor Chat
- **Actor:** Institution Administrator (`role = 'institution_admin'`).
- **Action:** `GET /api/v1/conversations/{conversation_id}` where conversation belongs to Student `ada@example.invalid`.
- **Backend Evaluation:**
  1. Router inspects `conversation.user_id`.
  2. Actor's `user.id` does not match `conversation.user_id`.
  3. `Conversation` model authorization policy explicitly specifies `OwnerOnly` (`current_user.id == conversation.user_id`).
  4. Platform and institution admin roles are excluded from `OwnerOnly` policies on student private artifacts.
- **Result:** **`403 Forbidden`** (`"Conversational interactions are private to the learner"`).

### Scenario C: Teacher Attempts to Edit Unassigned Course Offering
- **Actor:** Teacher (`user_id = 3333...`) assigned to "Section A" (`offering_id = AAAA...`).
- **Action:** `POST /api/v1/institutions/{inst_id}/offerings/BBBB.../lectures` (Section B).
- **Backend Evaluation:**
  1. System checks `teacher_assignments` table for `(course_offering_id = BBBB..., teacher_id = 3333...)`.
  2. No assignment record exists.
- **Result:** **`403 Forbidden`** (`"You are not assigned as an instructor for this course offering"`).

---

## 6. Backend Authorization Enforcement Pattern

Authorization is enforced via composable FastAPI dependency injection, never by relying on client-side UI hiding:

```python
def require_institution_permission(
    permission: str,
    scope_param: str | None = None,
):
    """
    Factory dependency checking:
    1. Active institution token/header context.
    2. Active membership in the target institution.
    3. Possession of the requisite permission.
    4. Compliance with campus/department scope limits.
    """
    def dependency(
        institution_id: UUID = Path(...),
        current_user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> InstitutionMembership:
        membership = (
            db.query(InstitutionMembership)
            .filter(
                InstitutionMembership.institution_id == institution_id,
                InstitutionMembership.user_id == current_user.id,
                InstitutionMembership.status == "active",
            )
            .first()
        )
        if not membership:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Not a member of this institution")
            
        if not has_permission(membership, permission):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Insufficient permissions")
            
        return membership

    return dependency
```
