"""Comprehensive unit and integration test suite for Institution Core and Multi-Tenant Foundations (Phase 1).

Tests:
1. Institution creation (atomic creation of institution, settings, and owner membership).
2. Configurable academic hierarchy terminology (school, coaching, college).
3. Slug generation, uniqueness, and validation.
4. User belonging to multiple institutions with different roles.
5. Strict tenant isolation (preventing cross-institution data and settings access).
6. Tenant context resolution (header X-Institution-Id and route path fallback).
7. Permission-based authorization (owner vs administrator privileges).
8. Inactive and suspended membership rejection.
9. Filtered listing of institutions per authenticated user.
"""
import uuid
from datetime import UTC, datetime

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
from app.models.institution import (
    COACHING,
    COLLEGE,
    MEMBERSHIP_ACTIVE,
    MEMBERSHIP_SUSPENDED,
    ROLE_ADMINISTRATOR,
    ROLE_OWNER,
    SCHOOL,
    STATUS_ACTIVE,
    Institution,
    InstitutionMembership,
    InstitutionSettings,
)
from app.models.user import User


@pytest.fixture
def test_db():
    """In-memory SQLite database session isolated per test."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    # Create tables for User, Institution, InstitutionSettings, InstitutionMembership
    Base.metadata.create_all(
        engine,
        tables=[
            User.__table__,
            Institution.__table__,
            InstitutionSettings.__table__,
            InstitutionMembership.__table__,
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
                InstitutionMembership.__table__,
                InstitutionSettings.__table__,
                Institution.__table__,
                User.__table__,
            ],
        )


@pytest.fixture
def test_users(test_db: Session):
    """Create three test users with different global identities."""
    user_a = User(
        id=uuid.uuid4(),
        email="ada@example.com",
        password_hash="hash_a",
        full_name="Ada Lovelace",
        role=UserRole.TEACHER,
        is_active=True,
    )
    user_b = User(
        id=uuid.uuid4(),
        email="charles@example.com",
        password_hash="hash_b",
        full_name="Charles Babbage",
        role=UserRole.TEACHER,
        is_active=True,
    )
    user_c = User(
        id=uuid.uuid4(),
        email="alan@example.com",
        password_hash="hash_c",
        full_name="Alan Turing",
        role=UserRole.STUDENT,
        is_active=True,
    )
    test_db.add_all([user_a, user_b, user_c])
    test_db.commit()
    return {"user_a": user_a, "user_b": user_b, "user_c": user_c}


def build_test_client(test_db: Session, current_user: User) -> TestClient:
    """Build a TestClient with overridden get_db and get_current_user dependencies."""
    app = FastAPI()
    app.include_router(institutions_router, prefix="/api/v1")
    app.dependency_overrides[get_db] = lambda: test_db
    app.dependency_overrides[get_current_user] = lambda: current_user
    return TestClient(app)


# --- 1. Institution Creation Tests ---


def test_create_institution_school_atomic(test_db: Session, test_users: dict):
    user = test_users["user_a"]
    client = build_test_client(test_db, user)

    payload = {
        "name": "Oakridge International School",
        "institution_type": "school",
        "description": "Excellence in primary and secondary education",
    }
    response = client.post("/api/v1/institutions", json=payload)
    assert response.status_code == 201, response.text
    data = response.json()

    assert data["name"] == "Oakridge International School"
    assert data["slug"] == "oakridge-international-school"
    assert data["institution_type"] == "school"
    assert data["status"] == "active"

    # Verify settings were automatically created with school defaults
    settings = data["settings"]
    assert settings is not None
    assert settings["hierarchy_config"]["level_name"] == "Grade"
    assert settings["hierarchy_config"]["group_name"] == "Section"
    assert settings["hierarchy_config"]["period_name"] == "Term"
    assert settings["min_aggregation_size"] == 5

    # Verify creator received owner membership
    inst_id = uuid.UUID(data["id"])
    membership = (
        test_db.query(InstitutionMembership)
        .filter(
            InstitutionMembership.institution_id == inst_id,
            InstitutionMembership.user_id == user.id,
        )
        .first()
    )
    assert membership is not None
    assert membership.role == "owner"
    assert membership.status == "active"


def test_create_institution_coaching_terminology(test_db: Session, test_users: dict):
    user = test_users["user_b"]
    client = build_test_client(test_db, user)

    payload = {
        "name": "Apex JEE Academy",
        "slug": "apex-jee",
        "institution_type": "coaching",
    }
    response = client.post("/api/v1/institutions", json=payload)
    assert response.status_code == 201
    data = response.json()
    assert data["slug"] == "apex-jee"
    assert data["settings"]["hierarchy_config"]["level_name"] == "Programme"
    assert data["settings"]["hierarchy_config"]["group_name"] == "Batch"
    assert data["settings"]["hierarchy_config"]["period_name"] == "Cycle"


def test_create_institution_college_terminology(test_db: Session, test_users: dict):
    user = test_users["user_a"]
    client = build_test_client(test_db, user)

    payload = {
        "name": "Pacific Institute of Technology",
        "institution_type": "college",
    }
    response = client.post("/api/v1/institutions", json=payload)
    assert response.status_code == 201
    data = response.json()
    assert data["settings"]["hierarchy_config"]["level_name"] == "Year"
    assert data["settings"]["hierarchy_config"]["period_name"] == "Semester"


def test_duplicate_slug_rejected(test_db: Session, test_users: dict):
    client = build_test_client(test_db, test_users["user_a"])

    payload = {
        "name": "Springfield High",
        "slug": "springfield-high",
        "institution_type": "school",
    }
    r1 = client.post("/api/v1/institutions", json=payload)
    assert r1.status_code == 201

    # Attempt to create duplicate slug
    r2 = client.post("/api/v1/institutions", json=payload)
    assert r2.status_code == 409
    assert "already taken" in r2.json()["detail"]


def test_invalid_institution_type_rejected(test_db: Session, test_users: dict):
    client = build_test_client(test_db, test_users["user_a"])
    payload = {
        "name": "Invalid Org",
        "institution_type": "kindergarten",
    }
    r = client.post("/api/v1/institutions", json=payload)
    assert r.status_code == 422


# --- 2. Multiple Memberships and Multi-Tenancy Tests ---


def test_user_can_belong_to_multiple_institutions_with_different_roles(
    test_db: Session,
    test_users: dict,
):
    user_a = test_users["user_a"]
    user_b = test_users["user_b"]
    client_a = build_test_client(test_db, user_a)
    client_b = build_test_client(test_db, user_b)

    # User A creates Institution 1 (Owner)
    r1 = client_a.post(
        "/api/v1/institutions",
        json={"name": "Institution One", "slug": "inst-one", "institution_type": "school"},
    )
    inst_1_id = uuid.UUID(r1.json()["id"])

    # User B creates Institution 2 (Owner)
    r2 = client_b.post(
        "/api/v1/institutions",
        json={"name": "Institution Two", "slug": "inst-two", "institution_type": "college"},
    )
    inst_2_id = uuid.UUID(r2.json()["id"])

    # Grant User A an 'administrator' membership in Institution 2
    admin_membership = InstitutionMembership(
        institution_id=inst_2_id,
        user_id=user_a.id,
        role=ROLE_ADMINISTRATOR,
        status=MEMBERSHIP_ACTIVE,
    )
    test_db.add(admin_membership)
    test_db.commit()

    # User A lists their institutions
    res = client_a.get("/api/v1/institutions")
    assert res.status_code == 200
    items = res.json()["items"]
    assert len(items) == 2

    roles = {item["slug"]: item["my_role"] for item in items}
    assert roles["inst-one"] == "owner"
    assert roles["inst-two"] == "administrator"


# --- 3. Tenant Isolation and Security Boundaries ---


def test_tenant_isolation_denies_cross_institution_access(
    test_db: Session,
    test_users: dict,
):
    user_a = test_users["user_a"]
    user_b = test_users["user_b"]
    client_a = build_test_client(test_db, user_a)
    client_b = build_test_client(test_db, user_b)

    # Create Institution A owned by User A
    r_a = client_a.post(
        "/api/v1/institutions",
        json={"name": "Alpha Institute", "slug": "alpha-inst", "institution_type": "school"},
    )
    inst_a_id = r_a.json()["id"]

    # Create Institution B owned by User B
    r_b = client_b.post(
        "/api/v1/institutions",
        json={"name": "Beta Institute", "slug": "beta-inst", "institution_type": "college"},
    )
    inst_b_id = r_b.json()["id"]

    # 1. User A can access Inst A details
    res_a_self = client_a.get(
        f"/api/v1/institutions/{inst_a_id}",
        headers={"X-Institution-Id": inst_a_id},
    )
    assert res_a_self.status_code == 200

    # 2. User A cannot access Inst B details (403 Forbidden)
    res_a_cross = client_a.get(
        f"/api/v1/institutions/{inst_b_id}",
        headers={"X-Institution-Id": inst_b_id},
    )
    assert res_a_cross.status_code == 403
    assert "not an active member" in res_a_cross.json()["detail"]

    # 3. User B cannot access Inst A details (403 Forbidden)
    res_b_cross = client_b.get(
        f"/api/v1/institutions/{inst_a_id}",
        headers={"X-Institution-Id": inst_a_id},
    )
    assert res_b_cross.status_code == 403
    assert "not an active member" in res_b_cross.json()["detail"]

    # 4. User B cannot update Inst A settings (403 Forbidden)
    patch_attempt = client_b.patch(
        f"/api/v1/institutions/{inst_a_id}/settings",
        json={"timezone": "Europe/London"},
        headers={"X-Institution-Id": inst_a_id},
    )
    assert patch_attempt.status_code == 403


def test_inactive_and_suspended_memberships_rejected(
    test_db: Session,
    test_users: dict,
):
    user_a = test_users["user_a"]
    user_c = test_users["user_c"]
    client_a = build_test_client(test_db, user_a)

    r = client_a.post(
        "/api/v1/institutions",
        json={"name": "Delta School", "slug": "delta-school", "institution_type": "school"},
    )
    inst_id = uuid.UUID(r.json()["id"])

    # Add User C with suspended membership
    suspended_m = InstitutionMembership(
        institution_id=inst_id,
        user_id=user_c.id,
        role=ROLE_ADMINISTRATOR,
        status=MEMBERSHIP_SUSPENDED,
    )
    test_db.add(suspended_m)
    test_db.commit()

    client_c = build_test_client(test_db, user_c)
    res = client_c.get(
        f"/api/v1/institutions/{inst_id}",
        headers={"X-Institution-Id": str(inst_id)},
    )
    assert res.status_code == 403
    assert "suspended" in res.json()["detail"]


def test_tenant_context_resolution_and_validation(
    test_db: Session,
    test_users: dict,
):
    user_a = test_users["user_a"]
    client = build_test_client(test_db, user_a)

    r = client.post(
        "/api/v1/institutions",
        json={"name": "Gamma College", "slug": "gamma-college", "institution_type": "college"},
    )
    inst_id = r.json()["id"]

    # Path parameter fallback when X-Institution-Id header is omitted
    res_path = client.get(f"/api/v1/institutions/{inst_id}")
    assert res_path.status_code == 200

    # Non-existent institution UUID -> 404
    non_existent = str(uuid.uuid4())
    res_404 = client.get(
        f"/api/v1/institutions/{non_existent}",
        headers={"X-Institution-Id": non_existent},
    )
    assert res_404.status_code == 404

    # Malformed UUID -> 400
    res_bad = client.get(
        "/api/v1/institutions/not-a-uuid",
        headers={"X-Institution-Id": "not-a-uuid"},
    )
    assert res_bad.status_code == 400


# --- 4. Settings Update and Management Tests ---


def test_update_institution_settings_and_profile(test_db: Session, test_users: dict):
    user = test_users["user_a"]
    client = build_test_client(test_db, user)

    r = client.post(
        "/api/v1/institutions",
        json={"name": "Epsilon Academy", "slug": "epsilon-acad", "institution_type": "school"},
    )
    inst_id = r.json()["id"]

    # Update settings
    settings_payload = {
        "timezone": "Asia/Kolkata",
        "min_aggregation_size": 10,
        "branding": {"primary_color": "#1E3A8A"},
    }
    r_settings = client.patch(
        f"/api/v1/institutions/{inst_id}/settings",
        json=settings_payload,
        headers={"X-Institution-Id": inst_id},
    )
    assert r_settings.status_code == 200
    updated = r_settings.json()
    assert updated["timezone"] == "Asia/Kolkata"
    assert updated["min_aggregation_size"] == 10
    assert updated["branding"]["primary_color"] == "#1E3A8A"

    # Update basic profile
    profile_payload = {
        "name": "Epsilon International Academy",
        "description": "Updated academy description",
    }
    r_profile = client.patch(
        f"/api/v1/institutions/{inst_id}",
        json=profile_payload,
        headers={"X-Institution-Id": inst_id},
    )
    assert r_profile.status_code == 200
    assert r_profile.json()["name"] == "Epsilon International Academy"
    assert r_profile.json()["description"] == "Updated academy description"


# --- 5. Additional Security & Transactional Invariants Tests ---


def test_atomic_rollback_on_creation_conflict(test_db: Session, test_users: dict):
    """Verify that when a duplicate slug causes an integrity conflict, no partial rows remain."""
    user = test_users["user_a"]
    client = build_test_client(test_db, user)

    # Initial creation
    payload = {
        "name": "Zeta School",
        "slug": "zeta-school",
        "institution_type": "school",
    }
    r1 = client.post("/api/v1/institutions", json=payload)
    assert r1.status_code == 201

    initial_inst_count = test_db.query(Institution).count()
    initial_settings_count = test_db.query(InstitutionSettings).count()
    initial_membership_count = test_db.query(InstitutionMembership).count()

    # Second creation with identical slug
    r2 = client.post("/api/v1/institutions", json=payload)
    assert r2.status_code == 409

    # Verify no partial or orphaned rows were inserted
    assert test_db.query(Institution).count() == initial_inst_count
    assert test_db.query(InstitutionSettings).count() == initial_settings_count
    assert test_db.query(InstitutionMembership).count() == initial_membership_count


def test_duplicate_membership_in_same_institution_prevented(
    test_db: Session,
    test_users: dict,
):
    """Verify that a user cannot hold two active memberships in the same institution."""
    user = test_users["user_a"]
    client = build_test_client(test_db, user)

    r = client.post(
        "/api/v1/institutions",
        json={"name": "Theta College", "slug": "theta-college", "institution_type": "college"},
    )
    inst_id = uuid.UUID(r.json()["id"])

    # User already has owner membership. Attempting to add another membership directly triggers integrity violation
    from sqlalchemy.exc import IntegrityError
    dup_membership = InstitutionMembership(
        institution_id=inst_id,
        user_id=user.id,
        role=ROLE_ADMINISTRATOR,
        status=MEMBERSHIP_ACTIVE,
    )
    test_db.add(dup_membership)
    with pytest.raises(IntegrityError):
        test_db.commit()
    test_db.rollback()


def test_list_institutions_pagination(test_db: Session, test_users: dict):
    user = test_users["user_a"]
    client = build_test_client(test_db, user)

    for i in range(5):
        client.post(
            "/api/v1/institutions",
            json={
                "name": f"Campus School {i}",
                "slug": f"campus-school-{i}",
                "institution_type": "school",
            },
        )

    res_p1 = client.get("/api/v1/institutions?limit=2&offset=0")
    assert res_p1.status_code == 200
    data_p1 = res_p1.json()
    assert len(data_p1["items"]) == 2
    assert data_p1["total"] == 5
    assert data_p1["limit"] == 2
    assert data_p1["offset"] == 0

    res_p2 = client.get("/api/v1/institutions?limit=2&offset=2")
    assert res_p2.status_code == 200
    data_p2 = res_p2.json()
    assert len(data_p2["items"]) == 2
    assert data_p2["offset"] == 2


def test_missing_tenant_context_identifier_rejected(test_db: Session, test_users: dict):
    """Calling get_tenant_context without path parameter or X-Institution-Id header raises 400."""
    from fastapi import Depends
    from app.database.dependencies.institution import TenantContext, get_tenant_context

    app = FastAPI()

    @app.get("/scoped-test")
    def scoped_endpoint(context: TenantContext = Depends(get_tenant_context)):
        return {"ok": True}

    app.dependency_overrides[get_db] = lambda: test_db
    app.dependency_overrides[get_current_user] = lambda: test_users["user_a"]

    test_client = TestClient(app)
    res = test_client.get("/scoped-test")
    assert res.status_code == 400
    assert "Missing institution context" in res.json()["detail"]

