"""Which institutional resources a member may see, resolved once and applied in SQL.

Phase 2 granted `ROLE_MEMBER` the `*.read` permissions, which decide whether a request
may call a list endpoint at all. They were never meant to decide *which rows* come back —
that is what an `InstitutionRoleAssignment` is for. Single-resource routes already asked
`validate_campus_access`, but the list routes asked nobody, so a member assigned to one
campus received every campus in the institution, and the total count agreed with them.

This module closes that gap. It resolves the set of resources a context may see, once per
request, and the repositories apply that set as a `WHERE ... IN` filter. Rows the member
may not see are therefore excluded **before** `LIMIT`, `OFFSET` and `COUNT`, so they
cannot reappear through pagination, a total, a search term or a tree walk.

## The rules, stated rather than implied

| Who | Sees |
| --- | --- |
| Membership `owner` / `administrator` | Everything in their institution |
| `academic_director` (institution scope) | Everything in their institution, read-only — its permissions come from the membership role, and `member` grants no writes |
| `campus_admin` (campus C) | Campus C; departments whose campus is C; groups whose campus is C |
| `department_head` (department D) | Department D; groups in D; and the campus D belongs to, so the department can be placed in context |
| `academic_coordinator` (group G) | Group G **and its descendants**; and the campus and department G belongs to, for context |
| `member` with no active assignment | Nothing. A list endpoint is not a way around having no scope |

Two deliberate non-rules. Access **never** travels upwards: a coordinator for a section
does not thereby see the whole grade, or its sibling sections. And a revoked or suspended
assignment grants nothing, because only `status = 'active'` rows are read, every request.
"""
from dataclasses import dataclass, field
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.academic_structure import (
    ROLE_ACADEMIC_COORDINATOR,
    ROLE_ACADEMIC_DIRECTOR,
    ROLE_CAMPUS_ADMIN,
    ROLE_DEPARTMENT_HEAD,
    AcademicGroup,
    Department,
    InstitutionRoleAssignment,
)
from app.models.institution import ROLE_ADMINISTRATOR, ROLE_OWNER

ASSIGNMENT_ACTIVE = "active"
# How deep a coordinator's inherited view may run. Matches the hierarchy depth limit the
# group service already enforces, so inheritance cannot outrun the tree it walks.
MAX_INHERITANCE_DEPTH = 10


@dataclass(frozen=True)
class VisibleScope:
    """What one member may see. `institution_wide` short-circuits every filter."""

    institution_wide: bool = False
    campus_ids: frozenset[UUID] = field(default_factory=frozenset)
    department_ids: frozenset[UUID] = field(default_factory=frozenset)
    group_ids: frozenset[UUID] = field(default_factory=frozenset)
    # True when the member holds no active assignment at all, which is reported rather
    # than silently behaving like an empty institution.
    unscoped_member: bool = False

    def sees_nothing(self) -> bool:
        return not self.institution_wide and not (
            self.campus_ids or self.department_ids or self.group_ids
        )

    def campus_filter(self) -> frozenset[UUID] | None:
        """`None` means no restriction; a set means restrict to it."""
        return None if self.institution_wide else self.campus_ids

    def department_filter(self) -> frozenset[UUID] | None:
        return None if self.institution_wide else self.department_ids

    def group_filter(self) -> frozenset[UUID] | None:
        return None if self.institution_wide else self.group_ids


def active_assignments(db: Session, institution_id: UUID,
                       user_id: UUID) -> list[InstitutionRoleAssignment]:
    """This user's live scoped assignments. Revoked ones are simply not read."""
    return list(db.scalars(select(InstitutionRoleAssignment).where(
        InstitutionRoleAssignment.institution_id == institution_id,
        InstitutionRoleAssignment.user_id == user_id,
        InstitutionRoleAssignment.status == ASSIGNMENT_ACTIVE,
    )))


def descendant_group_ids(db: Session, institution_id: UUID,
                         roots: set[UUID]) -> set[UUID]:
    """The given groups and everything beneath them, within one institution.

    Walked level by level against the database rather than loaded wholesale, and bounded
    by `MAX_INHERITANCE_DEPTH` so a cycle that slipped past the group service cannot spin
    here.
    """
    if not roots:
        return set()
    found = set(roots)
    frontier = set(roots)
    for _ in range(MAX_INHERITANCE_DEPTH):
        children = set(db.scalars(select(AcademicGroup.id).where(
            AcademicGroup.institution_id == institution_id,
            AcademicGroup.parent_group_id.in_(frontier),
        )))
        frontier = children - found
        if not frontier:
            break
        found |= frontier
    return found


def resolve_scope(db: Session, context) -> VisibleScope:
    """Work out what this tenant context may see, from its role and live assignments."""
    if context.role in (ROLE_OWNER, ROLE_ADMINISTRATOR):
        return VisibleScope(institution_wide=True)

    assignments = active_assignments(db, context.institution_id, context.user_id)
    if not assignments:
        # A member with no assignment has permission to call the endpoint and nothing
        # to see through it. That is the intended outcome, not an error.
        return VisibleScope(unscoped_member=True)

    if any(a.role == ROLE_ACADEMIC_DIRECTOR for a in assignments):
        # Institution-wide *reading*. Writing is refused earlier, by the membership
        # role, which for a member carries no write permission at all.
        return VisibleScope(institution_wide=True)

    campus_ids: set[UUID] = set()
    department_ids: set[UUID] = set()
    group_roots: set[UUID] = set()

    for assignment in assignments:
        if assignment.role == ROLE_CAMPUS_ADMIN and assignment.campus_id:
            campus_ids.add(assignment.campus_id)
        elif assignment.role == ROLE_DEPARTMENT_HEAD and assignment.department_id:
            department_ids.add(assignment.department_id)
        elif assignment.role == ROLE_ACADEMIC_COORDINATOR and assignment.academic_group_id:
            group_roots.add(assignment.academic_group_id)

    # Campuses held in their own right. `campus_ids` is widened below with campuses
    # that only give context, and those must never be used to reach groups: doing so
    # showed a department head every other department on their campus.
    administered_campuses = frozenset(campus_ids)

    # A campus administrator sees the departments and groups of their campus.
    if campus_ids:
        department_ids |= set(db.scalars(select(Department.id).where(
            Department.institution_id == context.institution_id,
            Department.campus_id.in_(campus_ids),
        )))

    # A department head sees the campus their department sits in, for context only;
    # it does not widen them to that campus's other departments.
    if department_ids:
        campus_ids |= {value for value in db.scalars(select(Department.campus_id).where(
            Department.institution_id == context.institution_id,
            Department.id.in_(department_ids),
        )) if value is not None}

    group_ids = descendant_group_ids(db, context.institution_id, group_roots)

    # Groups reachable through a campus or department assignment.
    if administered_campuses or department_ids:
        clauses = []
        if administered_campuses:
            clauses.append(AcademicGroup.campus_id.in_(administered_campuses))
        if department_ids:
            clauses.append(AcademicGroup.department_id.in_(department_ids))
        from sqlalchemy import or_

        group_ids |= set(db.scalars(select(AcademicGroup.id).where(
            AcademicGroup.institution_id == context.institution_id,
            or_(*clauses),
        )))

    # A coordinator sees the campus and department their groups belong to, so the group
    # can be placed in context. Still not that campus's other groups.
    if group_roots:
        for campus_value, department_value in db.execute(
            select(AcademicGroup.campus_id, AcademicGroup.department_id).where(
                AcademicGroup.institution_id == context.institution_id,
                AcademicGroup.id.in_(group_roots),
            )
        ).all():
            if campus_value:
                campus_ids.add(campus_value)
            if department_value:
                department_ids.add(department_value)

    return VisibleScope(
        institution_wide=False,
        campus_ids=frozenset(campus_ids),
        department_ids=frozenset(department_ids),
        group_ids=frozenset(group_ids),
    )
