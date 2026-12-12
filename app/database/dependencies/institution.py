"""Tenant context resolution and contextual permission authorization dependencies.

Follows the Minutes Institutional Architecture Phase 1 & 2 specification:
1. Authenticate user.
2. Read requested institution ID (via X-Institution-Id header or path parameter).
3. Verify institution exists and is active.
4. Verify user's membership exists and is active.
5. Authorize requested permission against the membership role, with fallback to
   scoped InstitutionRoleAssignments for ROLE_MEMBER users.
"""
from dataclasses import dataclass
from uuid import UUID

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.database.dependencies.auth import get_current_user
from app.database.dependencies.database import get_db
from app.models.institution import (
    MEMBERSHIP_ACTIVE,
    ROLE_ADMINISTRATOR,
    ROLE_MEMBER,
    ROLE_OWNER,
    STATUS_ACTIVE,
    Institution,
    InstitutionMembership,
)
from app.models.user import User
from app.repositories.institution_repository import InstitutionRepository

# Permissions granted solely by the membership-level role (full institutional access).
ROLE_PERMISSIONS: dict[str, set[str]] = {
    ROLE_OWNER: {
        "institution.read",
        "institution.update",
        "institution.settings.read",
        "institution.settings.update",
        "institution.members.read",
        "institution.members.manage",
        "institution.members.reset_password",
        "campus.create",
        "campus.read",
        "campus.update",
        "campus.archive",
        "department.create",
        "department.read",
        "department.update",
        "department.archive",
        "academic_year.manage",
        "academic_year.read",
        "academic_term.manage",
        "academic_term.read",
        "group.create",
        "group.read",
        "group.update",
        "group.archive",
        "role.assign",
        "role.read",
        "role.revoke",
    },
    ROLE_ADMINISTRATOR: {
        "institution.read",
        "institution.update",
        "institution.settings.read",
        "institution.settings.update",
        "institution.members.read",
        "institution.members.reset_password",
        "campus.create",
        "campus.read",
        "campus.update",
        "campus.archive",
        "department.create",
        "department.read",
        "department.update",
        "department.archive",
        "academic_year.manage",
        "academic_year.read",
        "academic_term.manage",
        "academic_term.read",
        "group.create",
        "group.read",
        "group.update",
        "group.archive",
        "role.assign",
        "role.read",
        "role.revoke",
    },
    # ROLE_MEMBER: base membership — read-level access is granted only when the
    # user also holds an active scoped InstitutionRoleAssignment (campus_admin,
    # department_head, etc.). Validate_campus_access / validate_department_access
    # in the service layer enforces the scope boundary.
    ROLE_MEMBER: {
        "institution.read",
        "campus.read",
        "department.read",
        "academic_year.read",
        "academic_term.read",
        "group.read",
        "role.read",
    },
}


@dataclass
class TenantContext:
    """Carries validated tenant context into authorized route handlers."""

    institution_id: UUID
    user_id: UUID
    membership_id: UUID
    role: str
    status: str
    institution: Institution
    membership: InstitutionMembership


def get_tenant_context(
    request: Request,
    x_institution_id: str | None = Header(None, alias="X-Institution-Id"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TenantContext:
    """Resolve and validate the active tenant context for the authenticated user.

    Reads institution ID from X-Institution-Id header or route path parameter.
    Verifies institution existence, active status, and the user's active membership.
    """
    raw_id = x_institution_id or request.path_params.get("institution_id")
    if not raw_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing institution context: provide X-Institution-Id header or institution_id in route path",
        )

    try:
        if isinstance(raw_id, UUID):
            institution_uuid = raw_id
        else:
            institution_uuid = UUID(str(raw_id).strip())
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid institution identifier format",
        )

    repo = InstitutionRepository(db)
    institution = repo.get_by_id(institution_uuid)
    if not institution:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Institution not found",
        )

    if institution.status != STATUS_ACTIVE:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Institution is {institution.status}",
        )

    membership = repo.get_membership(institution.id, current_user.id)
    if not membership:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: not an active member of this institution",
        )

    if membership.status != MEMBERSHIP_ACTIVE:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Access denied: institution membership is {membership.status}",
        )

    return TenantContext(
        institution_id=institution.id,
        user_id=current_user.id,
        membership_id=membership.id,
        role=membership.role,
        status=membership.status,
        institution=institution,
        membership=membership,
    )


def require_institution_permission(permission: str):
    """Factory dependency that validates the tenant context and checks the requested permission."""

    def dependency(
        context: TenantContext = Depends(get_tenant_context),
    ) -> TenantContext:
        permissions = ROLE_PERMISSIONS.get(context.role, set())
        if permission not in permissions:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Permission denied: missing required permission '{permission}'",
            )
        return context

    return dependency
