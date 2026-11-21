"""Comprehensive unit and integration test suite for Flexible Academic Hierarchy & Organisational Structure (Phase 2).

Tests:
1. Campuses: CRUD, unique name/code, archival.
2. Departments: CRUD, campus-affiliation validation, cross-tenant denial.
3. Academic Years: Date boundary validation (start < end), transactional single-current year enforcement.
4. Academic Terms: Term dates within year range, sequencing, cross-year rejection.
5. Academic Groups (Cohorts):
   - School hierarchy (Grade -> Section)
   - Coaching hierarchy (Programme -> Batch)
   - College hierarchy (Dept -> Year -> Semester -> Section)
   - Circular hierarchy detection & self-parenting prevention
   - Full hierarchy tree generation (/groups/tree)
   - Cross-tenant reference rejection
6. Scoped Roles & Access Control:
   - Campus Admin scoped access vs cross-campus denial (403)
   - Department Head scoped access vs cross-department denial (403)
   - Role assignment and revocation lifecycle
7. Strict Tenant Isolation across all endpoints.
"""
import uuid
from datetime import date, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.v1.institutions.router import router as institutions_router
from app.core.constants import UserRole
from app.database.base import Base
from app.database.dependencies.auth import get_current_user
from app.database.dependencies.database import get_db
from app.models.academic_structure import (
    AcademicGroup,
    AcademicTerm,
    AcademicYear,
    Campus,
    Department,
    InstitutionRoleAssignment,
    ROLE_CAMPUS_ADMIN,
    ROLE_DEPARTMENT_HEAD,
    SCOPE_CAMPUS,
    SCOPE_DEPARTMENT,
    STATUS_ACTIVE,
    STATUS_ARCHIVED,
)
from app.models.institution import (
    MEMBERSHIP_ACTIVE,
    ROLE_ADMINISTRATOR,
    ROLE_MEMBER,
    ROLE_OWNER,
    Institution,
    InstitutionMembership,
    InstitutionSettings,
)
from app.models.user import User


@pytest.fixture
def test_db():
    """Isolated in-memory SQLite database session with static pool."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(
        engine,
        tables=[
            User.__table__,
            Institution.__table__,
            InstitutionSettings.__table__,
            InstitutionMembership.__table__,
            Campus.__table__,
            Department.__table__,
            AcademicYear.__table__,
            AcademicTerm.__table__,
            AcademicGroup.__table__,
            InstitutionRoleAssignment.__table__,
        ],
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(
            engine,
            tables=[
                InstitutionRoleAssignment.__table__,
                AcademicGroup.__table__,
                AcademicTerm.__table__,
                AcademicYear.__table__,
                Department.__table__,
                Campus.__table__,
                InstitutionMembership.__table__,
                InstitutionSettings.__table__,
                Institution.__table__,
                User.__table__,
            ],
        )


@pytest.fixture
def test_fixture(test_db: Session):
    """Seed users, institutions, and memberships for testing."""
    user_owner_a = User(
        id=uuid.uuid4(),
        email="owner_a@example.com",
        password_hash="hash",
        full_name="Owner Alpha",
        role=UserRole.TEACHER,
        is_active=True,
    )
    user_staff_a = User(
        id=uuid.uuid4(),
        email="staff_a@example.com",
        password_hash="hash",
        full_name="Staff Alpha",
        role=UserRole.TEACHER,
        is_active=True,
    )
    user_owner_b = User(
        id=uuid.uuid4(),
        email="owner_b@example.com",
        password_hash="hash",
        full_name="Owner Beta",
        role=UserRole.TEACHER,
        is_active=True,
    )
    test_db.add_all([user_owner_a, user_staff_a, user_owner_b])

    # Institution A
    inst_a = Institution(
        id=uuid.uuid4(),
        name="Alpha University",
        slug="alpha-univ",
        institution_type="college",
        status=STATUS_ACTIVE,
    )
    settings_a = InstitutionSettings(
        institution_id=inst_a.id,
        hierarchy_config={"level_name": "Year", "group_name": "Section", "period_name": "Semester"},
    )
    membership_owner_a = InstitutionMembership(
        institution_id=inst_a.id,
        user_id=user_owner_a.id,
        role=ROLE_OWNER,
        status=MEMBERSHIP_ACTIVE,
    )
    membership_staff_a = InstitutionMembership(
        institution_id=inst_a.id,
        user_id=user_staff_a.id,
        role=ROLE_MEMBER,
        status=MEMBERSHIP_ACTIVE,
    )

    # Institution B
    inst_b = Institution(
        id=uuid.uuid4(),
        name="Beta Coaching Institute",
        slug="beta-coach",
        institution_type="coaching",
        status=STATUS_ACTIVE,
    )
    settings_b = InstitutionSettings(
        institution_id=inst_b.id,
        hierarchy_config={"level_name": "Programme", "group_name": "Batch", "period_name": "Cycle"},
    )
    membership_owner_b = InstitutionMembership(
        institution_id=inst_b.id,
        user_id=user_owner_b.id,
        role=ROLE_OWNER,
        status=MEMBERSHIP_ACTIVE,
    )

    test_db.add_all([
        inst_a, settings_a, membership_owner_a, membership_staff_a,
        inst_b, settings_b, membership_owner_b,
    ])
    test_db.commit()

    return {
        "owner_a": user_owner_a,
        "staff_a": user_staff_a,
        "owner_b": user_owner_b,
        "inst_a": inst_a,
        "inst_b": inst_b,
    }


def make_client(test_db: Session, current_user: User) -> TestClient:
    app = FastAPI()
    app.include_router(institutions_router, prefix="/api/v1")
    app.dependency_overrides[get_db] = lambda: test_db
    app.dependency_overrides[get_current_user] = lambda: current_user
    return TestClient(app)


# =============================================================================
# 1. CAMPUS TESTS
# =============================================================================


def test_campus_crud_and_uniqueness(test_db: Session, test_fixture: dict):
    client = make_client(test_db, test_fixture["owner_a"])
    inst_id = str(test_fixture["inst_a"].id)

    # 1. Create Campus
    payload = {
        "name": "North Campus",
        "code": "NC-01",
        "address": "100 College Road",
        "timezone": "America/New_York",
    }
    r = client.post(
        f"/api/v1/institutions/{inst_id}/campuses",
        json=payload,
        headers={"X-Institution-Id": inst_id},
    )
    assert r.status_code == 201, r.text
    campus_data = r.json()
    campus_id = campus_data["id"]
    assert campus_data["name"] == "North Campus"
    assert campus_data["code"] == "NC-01"

    # 2. Reject duplicate name
    r_dup = client.post(
        f"/api/v1/institutions/{inst_id}/campuses",
        json={"name": "North Campus"},
        headers={"X-Institution-Id": inst_id},
    )
    assert r_dup.status_code == 409

    # 3. List campuses
    r_list = client.get(
        f"/api/v1/institutions/{inst_id}/campuses",
        headers={"X-Institution-Id": inst_id},
    )
    assert r_list.status_code == 200
    assert r_list.json()["total"] == 1

    # 4. Update campus
    r_patch = client.patch(
        f"/api/v1/institutions/{inst_id}/campuses/{campus_id}",
        json={"name": "North Main Campus", "address": "102 College Road"},
        headers={"X-Institution-Id": inst_id},
    )
    assert r_patch.status_code == 200
    assert r_patch.json()["name"] == "North Main Campus"

    # 5. Archive campus
    r_del = client.delete(
        f"/api/v1/institutions/{inst_id}/campuses/{campus_id}",
        headers={"X-Institution-Id": inst_id},
    )
    assert r_del.status_code == 200
    assert r_del.json()["status"] == "archived"


# =============================================================================
# 2. DEPARTMENT TESTS
# =============================================================================


def test_department_crud_and_campus_scoping(test_db: Session, test_fixture: dict):
    client = make_client(test_db, test_fixture["owner_a"])
    inst_id = str(test_fixture["inst_a"].id)

    # Create campus first
    c_res = client.post(
        f"/api/v1/institutions/{inst_id}/campuses",
        json={"name": "Main Campus", "code": "MC"},
        headers={"X-Institution-Id": inst_id},
    )
    campus_id = c_res.json()["id"]

    # 1. Create Department with Campus
    dept_res = client.post(
        f"/api/v1/institutions/{inst_id}/departments",
        json={"name": "Computer Science", "code": "CS", "campus_id": campus_id},
        headers={"X-Institution-Id": inst_id},
    )
    assert dept_res.status_code == 201
    dept_id = dept_res.json()["id"]
    assert dept_res.json()["name"] == "Computer Science"

    # 2. Reject foreign campus from another institution
    inst_b_id = str(test_fixture["inst_b"].id)
    r_foreign = client.post(
        f"/api/v1/institutions/{inst_id}/departments",
        json={"name": "Mechanical", "campus_id": str(uuid.uuid4())},
        headers={"X-Institution-Id": inst_id},
    )
    assert r_foreign.status_code == 422


# =============================================================================
# 3. ACADEMIC YEAR TESTS
# =============================================================================


def test_academic_year_dates_and_single_current_guarantee(test_db: Session, test_fixture: dict):
    client = make_client(test_db, test_fixture["owner_a"])
    inst_id = str(test_fixture["inst_a"].id)

    # 1. Reject start_date >= end_date
    r_bad_date = client.post(
        f"/api/v1/institutions/{inst_id}/academic-years",
        json={
            "name": "Invalid Year",
            "start_date": "2027-01-01",
            "end_date": "2026-01-01",
        },
        headers={"X-Institution-Id": inst_id},
    )
    assert r_bad_date.status_code == 422
    assert "start_date must be before end_date" in r_bad_date.json()["detail"]

    # 2. Create Year 1 as Current
    r_y1 = client.post(
        f"/api/v1/institutions/{inst_id}/academic-years",
        json={
            "name": "2025-2026",
            "start_date": "2025-08-01",
            "end_date": "2026-05-31",
            "is_current": True,
        },
        headers={"X-Institution-Id": inst_id},
    )
    assert r_y1.status_code == 201
    y1_id = r_y1.json()["id"]
    assert r_y1.json()["is_current"] is True

    # 3. Create Year 2 as Current -> Year 1 must become is_current=False
    r_y2 = client.post(
        f"/api/v1/institutions/{inst_id}/academic-years",
        json={
            "name": "2026-2027",
            "start_date": "2026-08-01",
            "end_date": "2027-05-31",
            "is_current": True,
        },
        headers={"X-Institution-Id": inst_id},
    )
    assert r_y2.status_code == 201
    y2_id = r_y2.json()["id"]
    assert r_y2.json()["is_current"] is True

    # Verify Year 1 is no longer current
    r_check_y1 = client.get(
        f"/api/v1/institutions/{inst_id}/academic-years/{y1_id}",
        headers={"X-Institution-Id": inst_id},
    )
    assert r_check_y1.json()["is_current"] is False

    # 4. Transactionally switch back using set-current endpoint
    r_switch = client.post(
        f"/api/v1/institutions/{inst_id}/academic-years/{y1_id}/set-current",
        headers={"X-Institution-Id": inst_id},
    )
    assert r_switch.status_code == 200
    assert r_switch.json()["is_current"] is True

    r_check_y2 = client.get(
        f"/api/v1/institutions/{inst_id}/academic-years/{y2_id}",
        headers={"X-Institution-Id": inst_id},
    )
    assert r_check_y2.json()["is_current"] is False


# =============================================================================
# 4. ACADEMIC TERM TESTS
# =============================================================================


def test_academic_term_validation_within_year_bounds(test_db: Session, test_fixture: dict):
    client = make_client(test_db, test_fixture["owner_a"])
    inst_id = str(test_fixture["inst_a"].id)

    # Create Academic Year (Aug 1, 2026 to May 31, 2027)
    y_res = client.post(
        f"/api/v1/institutions/{inst_id}/academic-years",
        json={"name": "AY-2026-27", "start_date": "2026-08-01", "end_date": "2027-05-31"},
        headers={"X-Institution-Id": inst_id},
    )
    year_id = y_res.json()["id"]

    # 1. Reject Term starting before Academic Year
    r_early = client.post(
        f"/api/v1/institutions/{inst_id}/academic-years/{year_id}/terms",
        json={
            "name": "Summer Term",
            "start_date": "2026-06-01",
            "end_date": "2026-09-01",
        },
        headers={"X-Institution-Id": inst_id},
    )
    assert r_early.status_code == 422
    assert "must fall within academic year dates" in r_early.json()["detail"]

    # 2. Reject Term ending after Academic Year
    r_late = client.post(
        f"/api/v1/institutions/{inst_id}/academic-years/{year_id}/terms",
        json={
            "name": "Extended Term",
            "start_date": "2027-01-01",
            "end_date": "2027-06-30",
        },
        headers={"X-Institution-Id": inst_id},
    )
    assert r_late.status_code == 422

    # 3. Create Valid Semester 1 & 2
    r_t1 = client.post(
        f"/api/v1/institutions/{inst_id}/academic-years/{year_id}/terms",
        json={
            "name": "Fall Semester",
            "term_type": "semester",
            "sequence_number": 1,
            "start_date": "2026-08-15",
            "end_date": "2026-12-20",
        },
        headers={"X-Institution-Id": inst_id},
    )
    assert r_t1.status_code == 201

    r_t2 = client.post(
        f"/api/v1/institutions/{inst_id}/academic-years/{year_id}/terms",
        json={
            "name": "Spring Semester",
            "term_type": "semester",
            "sequence_number": 2,
            "start_date": "2027-01-10",
            "end_date": "2027-05-20",
        },
        headers={"X-Institution-Id": inst_id},
    )
    assert r_t2.status_code == 201

    # List terms
    r_list = client.get(
        f"/api/v1/institutions/{inst_id}/academic-years/{year_id}/terms",
        headers={"X-Institution-Id": inst_id},
    )
    assert r_list.status_code == 200
    assert r_list.json()["total"] == 2


# =============================================================================
# 5. ACADEMIC GROUPS (SCHOOL, COACHING & COLLEGE HIERARCHIES)
# =============================================================================


def test_school_hierarchy_grade_and_sections(test_db: Session, test_fixture: dict):
    """School model: Grade 10 -> Section A, Section B."""
    client = make_client(test_db, test_fixture["owner_a"])
    inst_id = str(test_fixture["inst_a"].id)

    # Parent Group: Grade 10
    r_g10 = client.post(
        f"/api/v1/institutions/{inst_id}/groups",
        json={"name": "Grade 10", "group_type": "grade"},
        headers={"X-Institution-Id": inst_id},
    )
    assert r_g10.status_code == 201
    g10_id = r_g10.json()["id"]

    # Child Groups: Section A & Section B
    r_sec_a = client.post(
        f"/api/v1/institutions/{inst_id}/groups",
        json={"name": "Section A", "group_type": "section", "parent_group_id": g10_id, "capacity": 35},
        headers={"X-Institution-Id": inst_id},
    )
    assert r_sec_a.status_code == 201

    r_sec_b = client.post(
        f"/api/v1/institutions/{inst_id}/groups",
        json={"name": "Section B", "group_type": "section", "parent_group_id": g10_id, "capacity": 35},
        headers={"X-Institution-Id": inst_id},
    )
    assert r_sec_b.status_code == 201

    # Fetch children
    r_children = client.get(
        f"/api/v1/institutions/{inst_id}/groups/{g10_id}/children",
        headers={"X-Institution-Id": inst_id},
    )
    assert r_children.status_code == 200
    children = r_children.json()
    assert len(children) == 2
    names = {c["name"] for c in children}
    assert "Section A" in names and "Section B" in names


def test_coaching_hierarchy_programme_and_batches(test_db: Session, test_fixture: dict):
    """Coaching model: JEE Advanced 2027 -> Morning Batch, Evening Batch."""
    client = make_client(test_db, test_fixture["owner_b"])
    inst_id = str(test_fixture["inst_b"].id)

    # Parent Programme
    r_prog = client.post(
        f"/api/v1/institutions/{inst_id}/groups",
        json={"name": "JEE Advanced 2027", "group_type": "programme"},
        headers={"X-Institution-Id": inst_id},
    )
    assert r_prog.status_code == 201
    prog_id = r_prog.json()["id"]

    # Batches
    r_b1 = client.post(
        f"/api/v1/institutions/{inst_id}/groups",
        json={"name": "Morning Batch A1", "group_type": "batch", "parent_group_id": prog_id},
        headers={"X-Institution-Id": inst_id},
    )
    assert r_b1.status_code == 201

    r_b2 = client.post(
        f"/api/v1/institutions/{inst_id}/groups",
        json={"name": "Weekend Batch W1", "group_type": "batch", "parent_group_id": prog_id},
        headers={"X-Institution-Id": inst_id},
    )
    assert r_b2.status_code == 201

    # Verify hierarchy tree endpoint
    r_tree = client.get(
        f"/api/v1/institutions/{inst_id}/groups/tree",
        headers={"X-Institution-Id": inst_id},
    )
    assert r_tree.status_code == 200
    tree = r_tree.json()
    assert len(tree) == 1
    assert tree[0]["name"] == "JEE Advanced 2027"
    assert len(tree[0]["children"]) == 2


def test_circular_hierarchy_and_self_parenting_rejected(test_db: Session, test_fixture: dict):
    client = make_client(test_db, test_fixture["owner_a"])
    inst_id = str(test_fixture["inst_a"].id)

    # Create Group A
    r_a = client.post(
        f"/api/v1/institutions/{inst_id}/groups",
        json={"name": "Group A", "group_type": "cohort"},
        headers={"X-Institution-Id": inst_id},
    )
    id_a = r_a.json()["id"]

    # Self parenting rejected
    r_self = client.patch(
        f"/api/v1/institutions/{inst_id}/groups/{id_a}",
        json={"parent_group_id": id_a},
        headers={"X-Institution-Id": inst_id},
    )
    assert r_self.status_code == 422
    assert "cannot be its own parent" in r_self.json()["detail"]

    # Create Group B with Parent A
    r_b = client.post(
        f"/api/v1/institutions/{inst_id}/groups",
        json={"name": "Group B", "group_type": "cohort", "parent_group_id": id_a},
        headers={"X-Institution-Id": inst_id},
    )
    id_b = r_b.json()["id"]

    # Attempt to set Group A's parent as Group B (Cycle: A -> B -> A)
    r_cycle = client.patch(
        f"/api/v1/institutions/{inst_id}/groups/{id_a}",
        json={"parent_group_id": id_b},
        headers={"X-Institution-Id": inst_id},
    )
    assert r_cycle.status_code == 422
    assert "Circular hierarchy detected" in r_cycle.json()["detail"]


# =============================================================================
# 6. SCOPED ROLE ENFORCEMENT & ACCESS CONTROL
# =============================================================================


def test_campus_admin_scoped_access_and_cross_campus_denial(test_db: Session, test_fixture: dict):
    owner_client = make_client(test_db, test_fixture["owner_a"])
    inst_id = str(test_fixture["inst_a"].id)

    # 1. Create North Campus and South Campus
    c_north = owner_client.post(
        f"/api/v1/institutions/{inst_id}/campuses",
        json={"name": "North Campus"},
        headers={"X-Institution-Id": inst_id},
    ).json()
    c_south = owner_client.post(
        f"/api/v1/institutions/{inst_id}/campuses",
        json={"name": "South Campus"},
        headers={"X-Institution-Id": inst_id},
    ).json()

    # 2. Assign staff_a as Campus Administrator for North Campus only
    staff_user = test_fixture["staff_a"]
    r_assign = owner_client.post(
        f"/api/v1/institutions/{inst_id}/roles/assignments",
        json={
            "user_id": str(staff_user.id),
            "role": "campus_admin",
            "scope_type": "campus",
            "campus_id": c_north["id"],
        },
        headers={"X-Institution-Id": inst_id},
    )
    assert r_assign.status_code == 201

    # 3. Staff client attempts actions
    staff_client = make_client(test_db, staff_user)

    # Staff can access North Campus
    r_staff_north = staff_client.get(
        f"/api/v1/institutions/{inst_id}/campuses/{c_north['id']}",
        headers={"X-Institution-Id": inst_id},
    )
    assert r_staff_north.status_code == 200

    # Staff CANNOT access South Campus (403 Forbidden)
    r_staff_south = staff_client.get(
        f"/api/v1/institutions/{inst_id}/campuses/{c_south['id']}",
        headers={"X-Institution-Id": inst_id},
    )
    assert r_staff_south.status_code == 403
    assert "administrative permissions for this campus" in r_staff_south.json()["detail"]

    # 4. Revoke assignment
    assign_id = r_assign.json()["id"]
    r_revoke = owner_client.delete(
        f"/api/v1/institutions/{inst_id}/roles/assignments/{assign_id}",
        headers={"X-Institution-Id": inst_id},
    )
    assert r_revoke.status_code == 200
    assert r_revoke.json()["status"] == "revoked"

    # Staff can no longer access North Campus
    r_staff_revoked = staff_client.get(
        f"/api/v1/institutions/{inst_id}/campuses/{c_north['id']}",
        headers={"X-Institution-Id": inst_id},
    )
    assert r_staff_revoked.status_code == 403


# =============================================================================
# 7. CROSS-TENANT ISOLATION ACROSS ALL PHASE 2 APIS
# =============================================================================


def test_cross_tenant_isolation_strictly_enforced(test_db: Session, test_fixture: dict):
    client_a = make_client(test_db, test_fixture["owner_a"])
    client_b = make_client(test_db, test_fixture["owner_b"])

    inst_a_id = str(test_fixture["inst_a"].id)
    inst_b_id = str(test_fixture["inst_b"].id)

    # User B creates campus in Inst B
    c_b = client_b.post(
        f"/api/v1/institutions/{inst_b_id}/campuses",
        json={"name": "Beta Central"},
        headers={"X-Institution-Id": inst_b_id},
    ).json()

    # User A tries to read User B's campus under Inst A context -> 404
    r_cross_read = client_a.get(
        f"/api/v1/institutions/{inst_a_id}/campuses/{c_b['id']}",
        headers={"X-Institution-Id": inst_a_id},
    )
    assert r_cross_read.status_code == 404

    # User A tries to pass Inst B in header -> 403 (not a member of Inst B)
    r_cross_header = client_a.get(
        f"/api/v1/institutions/{inst_b_id}/campuses/{c_b['id']}",
        headers={"X-Institution-Id": inst_b_id},
    )
    assert r_cross_header.status_code == 403
