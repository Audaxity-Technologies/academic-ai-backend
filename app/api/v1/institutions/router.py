"""API endpoints for institution lifecycle, configuration, and memberships."""
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, EmailStr
from sqlalchemy.orm import Session

from app.database.dependencies.auth import get_current_user
from app.database.dependencies.database import get_db
from app.database.dependencies.institution import (
    TenantContext,
    require_institution_permission,
)
from app.models.user import User
from app.schemas.institution import (
    InstitutionCreate,
    InstitutionDetailResponse,
    InstitutionResponse,
    InstitutionSettingsResponse,
    InstitutionSettingsUpdate,
    InstitutionUpdate,
    PaginatedInstitutionsResponse,
)
from app.services.institution_service import InstitutionService
from app.services.password_reset import admin_reset_link
from app.api.v1.institutions.academic_structure_router import router as academic_structure_router
from app.api.v1.institutions.academic_link_router import router as academic_link_router
from app.api.v1.institutions.delivery_router import router as delivery_router

router = APIRouter(
    prefix="/institutions",
    tags=["Institutions"],
)

router.include_router(academic_structure_router)
# The bridge between the hierarchy and the academic engine.
router.include_router(academic_link_router)
# Delivery oversight: whether teaching is actually reaching students.
router.include_router(delivery_router)


@router.post(
    "",
    response_model=InstitutionDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new institution",
)
def create_institution(
    data: InstitutionCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Atomically create a new institution, its settings, and assign the creator as owner."""
    service = InstitutionService(db)
    institution, _ = service.create_institution(data, creator=current_user)
    return institution


@router.get(
    "",
    response_model=PaginatedInstitutionsResponse,
    status_code=status.HTTP_200_OK,
    summary="List institutions the current user belongs to",
)
def list_my_institutions(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """List all institutions where the authenticated user has an active membership."""
    service = InstitutionService(db)
    items, total = service.list_user_institutions(
        user_id=current_user.id,
        limit=limit,
        offset=offset,
    )
    return {
        "items": items,
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.get(
    "/{institution_id}",
    response_model=InstitutionDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="Get institution details",
)
def get_institution(
    institution_id: UUID,
    context: TenantContext = Depends(require_institution_permission("institution.read")),
    db: Session = Depends(get_db),
):
    """Retrieve details and settings for the specified institution."""
    service = InstitutionService(db)
    return service.get_institution(context.institution_id)


@router.patch(
    "/{institution_id}",
    response_model=InstitutionResponse,
    status_code=status.HTTP_200_OK,
    summary="Update institution basic profile",
)
def update_institution(
    institution_id: UUID,
    data: InstitutionUpdate,
    context: TenantContext = Depends(require_institution_permission("institution.update")),
    db: Session = Depends(get_db),
):
    """Update basic profile information (name, description) for an institution."""
    service = InstitutionService(db)
    return service.update_institution(context.institution_id, data)


@router.get(
    "/{institution_id}/settings",
    response_model=InstitutionSettingsResponse,
    status_code=status.HTTP_200_OK,
    summary="Get institution settings",
)
def get_institution_settings(
    institution_id: UUID,
    context: TenantContext = Depends(require_institution_permission("institution.settings.read")),
    db: Session = Depends(get_db),
):
    """Retrieve configuration settings for an institution."""
    service = InstitutionService(db)
    return service.get_settings(context.institution_id)


@router.patch(
    "/{institution_id}/settings",
    response_model=InstitutionSettingsResponse,
    status_code=status.HTTP_200_OK,
    summary="Update institution settings",
)
def update_institution_settings(
    institution_id: UUID,
    data: InstitutionSettingsUpdate,
    context: TenantContext = Depends(require_institution_permission("institution.settings.update")),
    db: Session = Depends(get_db),
):
    """Update configurable settings (hierarchy terminology, timezone, branding, feature flags)."""
    service = InstitutionService(db)
    return service.update_settings(context.institution_id, data)


class ResetLinkRequest(BaseModel):
    email: EmailStr


@router.post("/{institution_id}/password-reset-links",
             summary="Issue a password reset link for a member")
def issue_password_reset_link(
    institution_id: UUID,
    body: ResetLinkRequest,
    context: TenantContext = Depends(
        require_institution_permission("institution.members.reset_password")),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """A one-time link that lets a member who is locked out choose a new password.

    For owners and administrators, who pass the link on in person or through a
    channel they trust. It works for plain members of this institution only.
    """
    return admin_reset_link(db, context.institution_id, current_user, body.email)
