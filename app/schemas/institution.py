"""Pydantic schemas for institutions, settings, and memberships."""
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


InstitutionType = Literal["school", "coaching", "college"]
InstitutionStatus = Literal["active", "suspended", "archived"]
MembershipRole = Literal["owner", "administrator"]
MembershipStatus = Literal["active", "suspended", "invited"]


class InstitutionSettingsBase(BaseModel):
    hierarchy_config: dict[str, Any] | None = None
    timezone: str = Field(default="UTC", max_length=50)
    language: str = Field(default="en", max_length=20)
    branding: dict[str, Any] | None = None
    features: dict[str, Any] | None = None
    min_aggregation_size: int = Field(default=5, ge=1)


class InstitutionSettingsCreate(InstitutionSettingsBase):
    pass


class InstitutionSettingsUpdate(BaseModel):
    hierarchy_config: dict[str, Any] | None = None
    timezone: str | None = Field(default=None, max_length=50)
    language: str | None = Field(default=None, max_length=20)
    branding: dict[str, Any] | None = None
    features: dict[str, Any] | None = None
    min_aggregation_size: int | None = Field(default=None, ge=1)


class InstitutionSettingsResponse(BaseModel):
    id: UUID
    institution_id: UUID
    hierarchy_config: dict[str, Any] | None
    timezone: str
    language: str
    branding: dict[str, Any] | None
    features: dict[str, Any] | None
    min_aggregation_size: int
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class InstitutionCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    slug: str | None = Field(
        default=None,
        min_length=2,
        max_length=100,
        pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$",
    )
    institution_type: InstitutionType
    description: str | None = None
    settings: InstitutionSettingsCreate | None = None


class InstitutionUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None


class InstitutionMembershipResponse(BaseModel):
    id: UUID
    institution_id: UUID
    user_id: UUID
    role: str
    status: str
    joined_at: datetime
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class InstitutionResponse(BaseModel):
    id: UUID
    name: str
    slug: str
    institution_type: str
    description: str | None
    status: str
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class InstitutionDetailResponse(InstitutionResponse):
    settings: InstitutionSettingsResponse | None = None


class InstitutionWithMembershipResponse(BaseModel):
    id: UUID
    name: str
    slug: str
    institution_type: str
    description: str | None
    status: str
    my_role: str
    my_membership_status: str
    has_oversight: bool = False
    oversight_role: str | None = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class PaginatedInstitutionsResponse(BaseModel):
    items: list[InstitutionWithMembershipResponse]
    total: int
    limit: int
    offset: int
