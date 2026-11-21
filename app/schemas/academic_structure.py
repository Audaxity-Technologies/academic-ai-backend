"""Pydantic schemas for campuses, departments, academic years, terms, cohorts, and scoped roles."""
from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

StatusType = Literal["active", "inactive", "archived"]
YearStatusType = Literal["planned", "active", "completed", "archived"]
TermType = Literal["semester", "trimester", "quarter", "cycle", "custom"]
ScopedRoleType = Literal[
    "academic_director",
    "campus_admin",
    "department_head",
    "academic_coordinator",
]
AssignmentScopeType = Literal["institution", "campus", "department", "group"]


# --- Extended Hierarchy Configuration ---


class HierarchyConfigSchema(BaseModel):
    campuses_enabled: bool = True
    departments_enabled: bool = True
    academic_year_terminology: str = "Academic Year"
    academic_term_terminology: str = "Term"
    academic_group_terminology: str = "Class / Section"
    allowed_group_types: list[str] = [
        "grade",
        "section",
        "batch",
        "programme",
        "semester",
        "cohort",
    ]
    group_nesting_enabled: bool = True
    max_nesting_depth: int = Field(default=5, ge=1, le=10)
    academic_year_mandatory_for_groups: bool = False
    academic_term_mandatory_for_groups: bool = False
    level_name: str | None = None
    group_name: str | None = None
    period_name: str | None = None
    curriculum_name: str | None = None


# --- Campus Schemas ---


class CampusCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    code: str | None = Field(default=None, max_length=50)
    description: str | None = None
    address: str | None = None
    timezone: str | None = Field(default=None, max_length=50)


class CampusUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    code: str | None = Field(default=None, max_length=50)
    description: str | None = None
    address: str | None = None
    timezone: str | None = Field(default=None, max_length=50)
    status: StatusType | None = None


class CampusResponse(BaseModel):
    id: UUID
    institution_id: UUID
    name: str
    code: str | None
    description: str | None
    address: str | None
    timezone: str | None
    status: str
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class PaginatedCampusesResponse(BaseModel):
    items: list[CampusResponse]
    total: int
    limit: int
    offset: int


# --- Department Schemas ---


class DepartmentCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    code: str | None = Field(default=None, max_length=50)
    campus_id: UUID | None = None
    description: str | None = None


class DepartmentUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    code: str | None = Field(default=None, max_length=50)
    campus_id: UUID | None = None
    description: str | None = None
    status: StatusType | None = None


class DepartmentResponse(BaseModel):
    id: UUID
    institution_id: UUID
    campus_id: UUID | None
    name: str
    code: str | None
    description: str | None
    status: str
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class PaginatedDepartmentsResponse(BaseModel):
    items: list[DepartmentResponse]
    total: int
    limit: int
    offset: int


# --- Academic Year Schemas ---


class AcademicYearCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    code: str | None = Field(default=None, max_length=50)
    start_date: date
    end_date: date
    status: YearStatusType = "planned"
    is_current: bool = False


class AcademicYearUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    code: str | None = Field(default=None, max_length=50)
    start_date: date | None = None
    end_date: date | None = None
    status: YearStatusType | None = None
    is_current: bool | None = None


class AcademicYearResponse(BaseModel):
    id: UUID
    institution_id: UUID
    name: str
    code: str | None
    start_date: date
    end_date: date
    status: str
    is_current: bool
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class PaginatedAcademicYearsResponse(BaseModel):
    items: list[AcademicYearResponse]
    total: int
    limit: int
    offset: int


# --- Academic Term Schemas ---


class AcademicTermCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    code: str | None = Field(default=None, max_length=50)
    term_type: TermType = "semester"
    sequence_number: int = Field(default=1, ge=1)
    start_date: date
    end_date: date
    status: YearStatusType = "planned"


class AcademicTermUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    code: str | None = Field(default=None, max_length=50)
    term_type: TermType | None = None
    sequence_number: int | None = Field(default=None, ge=1)
    start_date: date | None = None
    end_date: date | None = None
    status: YearStatusType | None = None


class AcademicTermResponse(BaseModel):
    id: UUID
    institution_id: UUID
    academic_year_id: UUID
    name: str
    code: str | None
    term_type: str
    sequence_number: int
    start_date: date
    end_date: date
    status: str
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class PaginatedAcademicTermsResponse(BaseModel):
    items: list[AcademicTermResponse]
    total: int
    limit: int
    offset: int


# --- Academic Group Schemas ---


class AcademicGroupCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    code: str | None = Field(default=None, max_length=50)
    group_type: str = Field(..., min_length=1, max_length=50)
    parent_group_id: UUID | None = None
    campus_id: UUID | None = None
    department_id: UUID | None = None
    academic_year_id: UUID | None = None
    academic_term_id: UUID | None = None
    description: str | None = None
    capacity: int | None = Field(default=None, ge=1)
    metadata_json: dict[str, Any] | None = None


class AcademicGroupUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    code: str | None = Field(default=None, max_length=50)
    group_type: str | None = Field(default=None, min_length=1, max_length=50)
    parent_group_id: UUID | None = None
    campus_id: UUID | None = None
    department_id: UUID | None = None
    academic_year_id: UUID | None = None
    academic_term_id: UUID | None = None
    description: str | None = None
    capacity: int | None = Field(default=None, ge=1)
    status: StatusType | None = None
    metadata_json: dict[str, Any] | None = None


class AcademicGroupResponse(BaseModel):
    id: UUID
    institution_id: UUID
    campus_id: UUID | None
    department_id: UUID | None
    academic_year_id: UUID | None
    academic_term_id: UUID | None
    parent_group_id: UUID | None
    name: str
    code: str | None
    group_type: str
    description: str | None
    capacity: int | None
    status: str
    metadata_json: dict[str, Any] | None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class AcademicGroupTreeNode(AcademicGroupResponse):
    children: list["AcademicGroupTreeNode"] = []


AcademicGroupTreeNode.model_rebuild()


class PaginatedAcademicGroupsResponse(BaseModel):
    items: list[AcademicGroupResponse]
    total: int
    limit: int
    offset: int


# --- Scoped Role Assignment Schemas ---


class RoleAssignmentCreate(BaseModel):
    user_id: UUID
    role: ScopedRoleType
    scope_type: AssignmentScopeType
    campus_id: UUID | None = None
    department_id: UUID | None = None
    academic_group_id: UUID | None = None


class RoleAssignmentResponse(BaseModel):
    id: UUID
    institution_id: UUID
    user_id: UUID
    membership_id: UUID
    role: str
    scope_type: str
    campus_id: UUID | None
    department_id: UUID | None
    academic_group_id: UUID | None
    status: str
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class PaginatedRoleAssignmentsResponse(BaseModel):
    items: list[RoleAssignmentResponse]
    total: int
    limit: int
    offset: int
