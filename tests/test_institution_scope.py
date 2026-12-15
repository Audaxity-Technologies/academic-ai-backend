"""A list endpoint is not a way around having no scope.

Phase 2 granted `ROLE_MEMBER` the `*.read` permissions, which say whether a request may
call a list endpoint. They were never meant to say which rows come back. These tests hold
the boundary: what a member may see is decided by their active scoped assignments, that
decision reaches the database, and nothing unauthorised reappears through a total, a
later page, a filter or a tree walk.
"""
import uuid

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.constants import UserRole
from app.database.base import Base
from app.database.dependencies.institution import TenantContext
from app.models.academic_structure import (
    ROLE_ACADEMIC_COORDINATOR,
    ROLE_ACADEMIC_DIRECTOR,
    ROLE_CAMPUS_ADMIN,
    ROLE_DEPARTMENT_HEAD,
    SCOPE_CAMPUS,
    SCOPE_DEPARTMENT,
    SCOPE_GROUP,
    SCOPE_INSTITUTION,
    STATUS_ACTIVE,
    AcademicGroup,
    AcademicTerm,
    AcademicYear,
    Campus,
    Department,
    InstitutionRoleAssignment,
)
from app.models.institution import (
    MEMBERSHIP_ACTIVE,
    ROLE_MEMBER,
    ROLE_OWNER,
    Institution,
    InstitutionMembership,
    InstitutionSettings,
)
from app.models.user import User
from app.services.academic_structure_service import AcademicStructureService
from app.services.institution_scope import resolve_scope
from app.services.institution_service import InstitutionService

TABLES = [
    User.__table__, Institution.__table__, InstitutionSettings.__table__,
    InstitutionMembership.__table__, Campus.__table__, Department.__table__,
    AcademicYear.__table__, AcademicTerm.__table__, AcademicGroup.__table__,
    InstitutionRoleAssignment.__table__,
]


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:",
                           connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    Base.metadata.create_all(engine, tables=TABLES)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def world(db: Session):
    """One institution, two campuses, and a member for each kind of scoped role."""
    institution = Institution(id=uuid.uuid4(), name="Scope College",
                              slug="scope-college", institution_type="college",
                              status="active")
    db.add(institution)
    db.flush()

    north = Campus(id=uuid.uuid4(), institution_id=institution.id, name="North",
                   status=STATUS_ACTIVE)
    south = Campus(id=uuid.uuid4(), institution_id=institution.id, name="South",
                   status=STATUS_ACTIVE)
    db.add_all([north, south])
    db.flush()

    physics = Department(id=uuid.uuid4(), institution_id=institution.id,
                         campus_id=north.id, name="Physics", status=STATUS_ACTIVE)
    history = Department(id=uuid.uuid4(), institution_id=institution.id,
                         campus_id=south.id, name="History", status=STATUS_ACTIVE)
    db.add_all([physics, history])
    db.flush()

    # A two-level group tree on the north campus, and one unrelated group on the south.
    year_one = AcademicGroup(id=uuid.uuid4(), institution_id=institution.id,
                             campus_id=north.id, department_id=physics.id,
                             name="Physics Year 1", group_type="year",
                             status=STATUS_ACTIVE)
    db.add(year_one)
    db.flush()
    section_a = AcademicGroup(id=uuid.uuid4(), institution_id=institution.id,
                              campus_id=north.id, department_id=physics.id,
                              parent_group_id=year_one.id, name="Physics Y1 Section A",
                              group_type="section", status=STATUS_ACTIVE)
    southern = AcademicGroup(id=uuid.uuid4(), institution_id=institution.id,
                             campus_id=south.id, department_id=history.id,
                             name="History Year 1", group_type="year",
                             status=STATUS_ACTIVE)
    db.add_all([section_a, southern])
    db.flush()

    def member(label: str, role: str = ROLE_MEMBER):
        user = User(id=uuid.uuid4(), email=f"{label}@example.com",
                    password_hash="hash", full_name=label, role=UserRole.TEACHER,
                    is_active=True)
        db.add(user)
        db.flush()
        membership = InstitutionMembership(id=uuid.uuid4(),
                                           institution_id=institution.id,
                                           user_id=user.id, role=role,
                                           status=MEMBERSHIP_ACTIVE)
        db.add(membership)
        db.flush()
        return user, membership

    people = {name: member(name) for name in
              ("owner", "campus_admin", "dept_head", "coordinator", "director",
               "unscoped")}
    people["owner"][1].role = ROLE_OWNER
    db.flush()

    def assign(label, role, scope_type, **scope):
        user, membership = people[label]
        row = InstitutionRoleAssignment(
            id=uuid.uuid4(), institution_id=institution.id, user_id=user.id,
            membership_id=membership.id, role=role, scope_type=scope_type,
            status="active", **scope)
        db.add(row)
        db.flush()
        return row

    assignments = {
        "campus_admin": assign("campus_admin", ROLE_CAMPUS_ADMIN, SCOPE_CAMPUS,
                               campus_id=north.id),
        "dept_head": assign("dept_head", ROLE_DEPARTMENT_HEAD, SCOPE_DEPARTMENT,
                            department_id=physics.id),
        "coordinator": assign("coordinator", ROLE_ACADEMIC_COORDINATOR, SCOPE_GROUP,
                              academic_group_id=year_one.id),
        "director": assign("director", ROLE_ACADEMIC_DIRECTOR, SCOPE_INSTITUTION),
    }
    db.commit()
    return {
        "institution": institution, "north": north, "south": south,
        "physics": physics, "history": history, "year_one": year_one,
        "section_a": section_a, "southern": southern, "people": people,
        "assignments": assignments,
    }


def context_for(world, label):
    user, membership = world["people"][label]
    return TenantContext(
        institution_id=world["institution"].id, user_id=user.id,
        membership_id=membership.id, role=membership.role,
        status=membership.status, institution=world["institution"],
        membership=membership,
    )


# --- What each role resolves to --------------------------------------------------------

def test_an_owner_sees_the_whole_institution(db, world):
    assert resolve_scope(db, context_for(world, "owner")).institution_wide is True


def test_an_academic_director_reads_institution_wide(db, world):
    assert resolve_scope(db, context_for(world, "director")).institution_wide is True


def test_a_member_with_no_assignment_sees_nothing(db, world):
    scope = resolve_scope(db, context_for(world, "unscoped"))
    assert scope.institution_wide is False
    assert scope.unscoped_member is True
    assert scope.sees_nothing() is True


def test_a_campus_admin_is_held_to_their_campus(db, world):
    scope = resolve_scope(db, context_for(world, "campus_admin"))
    assert scope.campus_ids == frozenset({world["north"].id})
    # Their campus's departments and groups come with it.
    assert world["physics"].id in scope.department_ids
    assert world["history"].id not in scope.department_ids
    assert world["southern"].id not in scope.group_ids


def test_a_department_head_does_not_gain_the_campus_around_them(db, world):
    # Two departments on one campus. The head of one was shown the other's groups,
    # and through them its courses, teachers and student figures.
    chemistry = Department(id=uuid.uuid4(), institution_id=world["institution"].id,
                           campus_id=world["north"].id, name="Chemistry",
                           status=STATUS_ACTIVE)
    db.add(chemistry)
    db.flush()
    neighbour = AcademicGroup(id=uuid.uuid4(), institution_id=world["institution"].id,
                              campus_id=world["north"].id, department_id=chemistry.id,
                              name="Chemistry Year 1", group_type="year",
                              status=STATUS_ACTIVE)
    db.add(neighbour)
    db.commit()

    scope = resolve_scope(db, context_for(world, "dept_head"))
    assert world["year_one"].id in scope.group_ids
    assert chemistry.id not in scope.department_ids
    assert neighbour.id not in scope.group_ids
    # The campus is still named, so the department can be placed.
    assert world["north"].id in scope.campus_ids
    # A campus administrator does oversee both.
    assert neighbour.id in resolve_scope(
        db, context_for(world, "campus_admin")).group_ids


@pytest.mark.parametrize(("label", "oversees", "role"), [
    ("owner", True, None),
    ("dept_head", True, ROLE_DEPARTMENT_HEAD),
    ("unscoped", False, None),
])
def test_the_institution_list_says_who_has_oversight(db, world, label, oversees, role):
    user, _ = world["people"][label]
    items, _ = InstitutionService(db).list_user_institutions(user.id)
    assert items[0]["has_oversight"] is oversees
    assert items[0]["oversight_role"] == role


def test_a_coordinator_inherits_descendants_but_never_climbs(db, world):
    scope = resolve_scope(db, context_for(world, "coordinator"))
    # The assigned group and everything beneath it.
    assert world["year_one"].id in scope.group_ids
    assert world["section_a"].id in scope.group_ids
    # Not a sibling subtree on another campus.
    assert world["southern"].id not in scope.group_ids


def test_a_coordinator_of_a_child_does_not_gain_the_parent(db, world):
    moved = world["assignments"]["coordinator"]
    moved.academic_group_id = world["section_a"].id
    db.commit()
    scope = resolve_scope(db, context_for(world, "coordinator"))
    assert world["section_a"].id in scope.group_ids
    # Access never travels upwards.
    assert world["year_one"].id not in scope.group_ids


def test_a_revoked_assignment_grants_nothing_immediately(db, world):
    context = context_for(world, "campus_admin")
    assert resolve_scope(db, context).campus_ids
    world["assignments"]["campus_admin"].status = "revoked"
    db.commit()
    scope = resolve_scope(db, context)
    assert scope.sees_nothing() is True
    assert scope.unscoped_member is True


# --- The listings themselves -----------------------------------------------------------

def service(db):
    return AcademicStructureService(db)


def test_a_campus_admin_lists_only_their_campus(db, world):
    items, total = service(db).list_campuses(
        world["institution"].id, context=context_for(world, "campus_admin"))
    assert [item.name for item in items] == ["North"]
    # The total agrees with the list rather than describing the whole institution.
    assert total == 1


def test_an_owner_still_lists_every_campus(db, world):
    items, total = service(db).list_campuses(
        world["institution"].id, context=context_for(world, "owner"))
    assert {item.name for item in items} == {"North", "South"}
    assert total == 2


def test_an_unscoped_member_gets_an_empty_list_not_the_institution(db, world):
    context = context_for(world, "unscoped")
    items, total = service(db).list_campuses(world["institution"].id, context=context)
    assert items == [] and total == 0
    departments, dept_total = service(db).list_departments(
        world["institution"].id, context=context)
    assert departments == [] and dept_total == 0
    groups, group_total = service(db).list_groups(
        world["institution"].id, context=context)
    assert groups == [] and group_total == 0


def test_a_department_head_lists_only_their_department(db, world):
    items, total = service(db).list_departments(
        world["institution"].id, context=context_for(world, "dept_head"))
    assert [item.name for item in items] == ["Physics"]
    assert total == 1


def test_pagination_cannot_surface_an_unauthorised_row(db, world):
    context = context_for(world, "campus_admin")
    # One visible campus: page two must be empty, not "the other one".
    first, total = service(db).list_campuses(world["institution"].id, limit=1,
                                             offset=0, context=context)
    second, _ = service(db).list_campuses(world["institution"].id, limit=1,
                                          offset=1, context=context)
    assert [item.name for item in first] == ["North"]
    assert second == []
    assert total == 1


def test_a_status_filter_cannot_widen_the_scope(db, world):
    world["south"].status = "archived"
    db.commit()
    context = context_for(world, "campus_admin")
    items, total = service(db).list_campuses(world["institution"].id,
                                             status_filter="archived",
                                             context=context)
    # The archived campus belongs to another scope, so filtering for it finds nothing.
    assert items == [] and total == 0


def test_an_explicit_campus_filter_cannot_reach_another_campus(db, world):
    context = context_for(world, "campus_admin")
    items, total = service(db).list_departments(
        world["institution"].id, campus_id=world["south"].id, context=context)
    # Naming the south campus does not grant it.
    assert items == [] and total == 0


def test_the_group_tree_contains_only_visible_nodes(db, world):
    tree = service(db).get_group_tree(world["institution"].id,
                                      context=context_for(world, "coordinator"))
    names = []

    def walk(nodes):
        for node in nodes:
            names.append(node.name)
            walk(node.children or [])

    walk(tree)
    assert "Physics Year 1" in names
    assert "Physics Y1 Section A" in names
    assert "History Year 1" not in names


def test_child_listing_refuses_a_parent_the_caller_cannot_see(db, world):
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as refused:
        service(db).get_child_groups(world["institution"].id, world["southern"].id,
                                     context=context_for(world, "coordinator"))
    assert refused.value.status_code == 404


def test_role_assignments_are_not_a_map_of_the_institution(db, world):
    items, total = service(db).list_role_assignments(
        world["institution"].id, context=context_for(world, "campus_admin"))
    # A scoped member sees their own assignment and nobody else's.
    assert total == 1
    assert items[0].user_id == world["people"]["campus_admin"][0].id

    everything, all_total = service(db).list_role_assignments(
        world["institution"].id, context=context_for(world, "owner"))
    assert all_total >= 4


def test_an_internal_call_without_a_context_stays_unfiltered(db, world):
    # The service is also used internally, where there is no caller to narrow to.
    items, total = service(db).list_campuses(world["institution"].id)
    assert total == 2 and len(items) == 2


# --- Assignment integrity --------------------------------------------------------------

def test_a_suspended_member_cannot_be_given_a_scoped_role(db, world):
    from fastapi import HTTPException

    from app.schemas.academic_structure import RoleAssignmentCreate

    user, membership = world["people"]["unscoped"]
    membership.status = "suspended"
    db.commit()
    with pytest.raises(HTTPException) as refused:
        service(db).assign_scoped_role(world["institution"].id, RoleAssignmentCreate(
            user_id=user.id, role=ROLE_CAMPUS_ADMIN, scope_type=SCOPE_CAMPUS,
            campus_id=world["north"].id))
    assert refused.value.status_code == 409
