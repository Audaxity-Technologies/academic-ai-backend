"""API router for campuses, departments, academic years, terms, cohorts, and scoped roles."""
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.database.dependencies.database import get_db
from app.database.dependencies.institution import (
    TenantContext,
    require_institution_permission,
)
from app.schemas.academic_structure import (
    AcademicGroupCreate,
    AcademicGroupResponse,
    AcademicGroupTreeNode,
    AcademicGroupUpdate,
    AcademicTermCreate,
    AcademicTermResponse,
    AcademicTermUpdate,
    AcademicYearCreate,
    AcademicYearResponse,
    AcademicYearUpdate,
    CampusCreate,
    CampusResponse,
    CampusUpdate,
    DepartmentCreate,
    DepartmentResponse,
    DepartmentUpdate,
    PaginatedAcademicGroupsResponse,
    PaginatedAcademicTermsResponse,
    PaginatedAcademicYearsResponse,
    PaginatedCampusesResponse,
    PaginatedDepartmentsResponse,
    PaginatedRoleAssignmentsResponse,
    RoleAssignmentCreate,
    RoleAssignmentResponse,
)
from app.services.academic_structure_service import AcademicStructureService

router = APIRouter()


# =============================================================================
# CAMPUSES
# =============================================================================


@router.post(
    "/{institution_id}/campuses",
    response_model=CampusResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new campus branch",
    tags=["Campuses"],
)
def create_campus(
    institution_id: UUID,
    data: CampusCreate,
    context: TenantContext = Depends(require_institution_permission("campus.create")),
    db: Session = Depends(get_db),
):
    service = AcademicStructureService(db)
    return service.create_campus(context.institution_id, data)


@router.get(
    "/{institution_id}/campuses",
    response_model=PaginatedCampusesResponse,
    status_code=status.HTTP_200_OK,
    summary="List all campuses for an institution",
    tags=["Campuses"],
)
def list_campuses(
    institution_id: UUID,
    status_filter: str | None = Query(None, alias="status"),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    context: TenantContext = Depends(require_institution_permission("campus.read")),
    db: Session = Depends(get_db),
):
    service = AcademicStructureService(db)
    items, total = service.list_campuses(
        institution_id=context.institution_id,
        status_filter=status_filter,
        limit=limit,
        offset=offset,
        context=context,
    )
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@router.get(
    "/{institution_id}/campuses/{campus_id}",
    response_model=CampusResponse,
    status_code=status.HTTP_200_OK,
    summary="Get campus details",
    tags=["Campuses"],
)
def get_campus(
    institution_id: UUID,
    campus_id: UUID,
    context: TenantContext = Depends(require_institution_permission("campus.read")),
    db: Session = Depends(get_db),
):
    service = AcademicStructureService(db)
    service.validate_campus_access(context, campus_id, operation="read")
    return service.get_campus(context.institution_id, campus_id)


@router.patch(
    "/{institution_id}/campuses/{campus_id}",
    response_model=CampusResponse,
    status_code=status.HTTP_200_OK,
    summary="Update campus details",
    tags=["Campuses"],
)
def update_campus(
    institution_id: UUID,
    campus_id: UUID,
    data: CampusUpdate,
    context: TenantContext = Depends(require_institution_permission("campus.update")),
    db: Session = Depends(get_db),
):
    service = AcademicStructureService(db)
    service.validate_campus_access(context, campus_id, operation="update")
    return service.update_campus(context.institution_id, campus_id, data)


@router.delete(
    "/{institution_id}/campuses/{campus_id}",
    response_model=CampusResponse,
    status_code=status.HTTP_200_OK,
    summary="Archive campus",
    tags=["Campuses"],
)
def archive_campus(
    institution_id: UUID,
    campus_id: UUID,
    context: TenantContext = Depends(require_institution_permission("campus.archive")),
    db: Session = Depends(get_db),
):
    service = AcademicStructureService(db)
    return service.archive_campus(context.institution_id, campus_id)


# =============================================================================
# DEPARTMENTS
# =============================================================================


@router.post(
    "/{institution_id}/departments",
    response_model=DepartmentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create an academic department",
    tags=["Departments"],
)
def create_department(
    institution_id: UUID,
    data: DepartmentCreate,
    context: TenantContext = Depends(require_institution_permission("department.create")),
    db: Session = Depends(get_db),
):
    service = AcademicStructureService(db)
    return service.create_department(context.institution_id, data)


@router.get(
    "/{institution_id}/departments",
    response_model=PaginatedDepartmentsResponse,
    status_code=status.HTTP_200_OK,
    summary="List departments",
    tags=["Departments"],
)
def list_departments(
    institution_id: UUID,
    campus_id: UUID | None = Query(None),
    status_filter: str | None = Query(None, alias="status"),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    context: TenantContext = Depends(require_institution_permission("department.read")),
    db: Session = Depends(get_db),
):
    service = AcademicStructureService(db)
    items, total = service.list_departments(
        institution_id=context.institution_id,
        campus_id=campus_id,
        status_filter=status_filter,
        limit=limit,
        offset=offset,
        context=context,
    )
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@router.get(
    "/{institution_id}/departments/{department_id}",
    response_model=DepartmentResponse,
    status_code=status.HTTP_200_OK,
    summary="Get department details",
    tags=["Departments"],
)
def get_department(
    institution_id: UUID,
    department_id: UUID,
    context: TenantContext = Depends(require_institution_permission("department.read")),
    db: Session = Depends(get_db),
):
    service = AcademicStructureService(db)
    service.validate_department_access(context, department_id, operation="read")
    return service.get_department(context.institution_id, department_id)


@router.patch(
    "/{institution_id}/departments/{department_id}",
    response_model=DepartmentResponse,
    status_code=status.HTTP_200_OK,
    summary="Update department details",
    tags=["Departments"],
)
def update_department(
    institution_id: UUID,
    department_id: UUID,
    data: DepartmentUpdate,
    context: TenantContext = Depends(require_institution_permission("department.update")),
    db: Session = Depends(get_db),
):
    service = AcademicStructureService(db)
    service.validate_department_access(context, department_id, operation="update")
    return service.update_department(context.institution_id, department_id, data)


@router.delete(
    "/{institution_id}/departments/{department_id}",
    response_model=DepartmentResponse,
    status_code=status.HTTP_200_OK,
    summary="Archive department",
    tags=["Departments"],
)
def archive_department(
    institution_id: UUID,
    department_id: UUID,
    context: TenantContext = Depends(require_institution_permission("department.archive")),
    db: Session = Depends(get_db),
):
    service = AcademicStructureService(db)
    return service.archive_department(context.institution_id, department_id)


# =============================================================================
# ACADEMIC YEARS
# =============================================================================


@router.post(
    "/{institution_id}/academic-years",
    response_model=AcademicYearResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create academic year",
    tags=["Academic Calendar"],
)
def create_academic_year(
    institution_id: UUID,
    data: AcademicYearCreate,
    context: TenantContext = Depends(require_institution_permission("academic_year.manage")),
    db: Session = Depends(get_db),
):
    service = AcademicStructureService(db)
    return service.create_academic_year(context.institution_id, data)


@router.get(
    "/{institution_id}/academic-years",
    response_model=PaginatedAcademicYearsResponse,
    status_code=status.HTTP_200_OK,
    summary="List academic years",
    tags=["Academic Calendar"],
)
def list_academic_years(
    institution_id: UUID,
    status_filter: str | None = Query(None, alias="status"),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    context: TenantContext = Depends(require_institution_permission("academic_year.read")),
    db: Session = Depends(get_db),
):
    service = AcademicStructureService(db)
    items, total = service.list_academic_years(
        institution_id=context.institution_id,
        status_filter=status_filter,
        limit=limit,
        offset=offset,
    )
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@router.get(
    "/{institution_id}/academic-years/{academic_year_id}",
    response_model=AcademicYearResponse,
    status_code=status.HTTP_200_OK,
    summary="Get academic year details",
    tags=["Academic Calendar"],
)
def get_academic_year(
    institution_id: UUID,
    academic_year_id: UUID,
    context: TenantContext = Depends(require_institution_permission("academic_year.read")),
    db: Session = Depends(get_db),
):
    service = AcademicStructureService(db)
    return service.get_academic_year(context.institution_id, academic_year_id)


@router.patch(
    "/{institution_id}/academic-years/{academic_year_id}",
    response_model=AcademicYearResponse,
    status_code=status.HTTP_200_OK,
    summary="Update academic year",
    tags=["Academic Calendar"],
)
def update_academic_year(
    institution_id: UUID,
    academic_year_id: UUID,
    data: AcademicYearUpdate,
    context: TenantContext = Depends(require_institution_permission("academic_year.manage")),
    db: Session = Depends(get_db),
):
    service = AcademicStructureService(db)
    return service.update_academic_year(context.institution_id, academic_year_id, data)


@router.post(
    "/{institution_id}/academic-years/{academic_year_id}/set-current",
    response_model=AcademicYearResponse,
    status_code=status.HTTP_200_OK,
    summary="Set academic year as current",
    tags=["Academic Calendar"],
)
def set_current_academic_year(
    institution_id: UUID,
    academic_year_id: UUID,
    context: TenantContext = Depends(require_institution_permission("academic_year.manage")),
    db: Session = Depends(get_db),
):
    service = AcademicStructureService(db)
    return service.set_current_academic_year(context.institution_id, academic_year_id)


# =============================================================================
# ACADEMIC TERMS
# =============================================================================


@router.post(
    "/{institution_id}/academic-years/{academic_year_id}/terms",
    response_model=AcademicTermResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create academic term within academic year",
    tags=["Academic Terms"],
)
def create_academic_term(
    institution_id: UUID,
    academic_year_id: UUID,
    data: AcademicTermCreate,
    context: TenantContext = Depends(require_institution_permission("academic_term.manage")),
    db: Session = Depends(get_db),
):
    service = AcademicStructureService(db)
    return service.create_academic_term(context.institution_id, academic_year_id, data)


@router.get(
    "/{institution_id}/academic-years/{academic_year_id}/terms",
    response_model=PaginatedAcademicTermsResponse,
    status_code=status.HTTP_200_OK,
    summary="List terms for academic year",
    tags=["Academic Terms"],
)
def list_academic_terms(
    institution_id: UUID,
    academic_year_id: UUID,
    status_filter: str | None = Query(None, alias="status"),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    context: TenantContext = Depends(require_institution_permission("academic_term.read")),
    db: Session = Depends(get_db),
):
    service = AcademicStructureService(db)
    items, total = service.list_academic_terms(
        institution_id=context.institution_id,
        academic_year_id=academic_year_id,
        status_filter=status_filter,
        limit=limit,
        offset=offset,
    )
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@router.get(
    "/{institution_id}/academic-years/{academic_year_id}/terms/{term_id}",
    response_model=AcademicTermResponse,
    status_code=status.HTTP_200_OK,
    summary="Get term details",
    tags=["Academic Terms"],
)
def get_academic_term(
    institution_id: UUID,
    academic_year_id: UUID,
    term_id: UUID,
    context: TenantContext = Depends(require_institution_permission("academic_term.read")),
    db: Session = Depends(get_db),
):
    service = AcademicStructureService(db)
    return service.get_academic_term(context.institution_id, academic_year_id, term_id)


@router.patch(
    "/{institution_id}/academic-years/{academic_year_id}/terms/{term_id}",
    response_model=AcademicTermResponse,
    status_code=status.HTTP_200_OK,
    summary="Update academic term",
    tags=["Academic Terms"],
)
def update_academic_term(
    institution_id: UUID,
    academic_year_id: UUID,
    term_id: UUID,
    data: AcademicTermUpdate,
    context: TenantContext = Depends(require_institution_permission("academic_term.manage")),
    db: Session = Depends(get_db),
):
    service = AcademicStructureService(db)
    return service.update_academic_term(context.institution_id, academic_year_id, term_id, data)


@router.delete(
    "/{institution_id}/academic-years/{academic_year_id}/terms/{term_id}",
    response_model=AcademicTermResponse,
    status_code=status.HTTP_200_OK,
    summary="Archive academic term",
    tags=["Academic Terms"],
)
def archive_academic_term(
    institution_id: UUID,
    academic_year_id: UUID,
    term_id: UUID,
    context: TenantContext = Depends(require_institution_permission("academic_term.manage")),
    db: Session = Depends(get_db),
):
    service = AcademicStructureService(db)
    return service.archive_academic_term(context.institution_id, academic_year_id, term_id)


# =============================================================================
# ACADEMIC GROUPS (COHORTS, GRADES, SECTIONS, BATCHES)
# =============================================================================


@router.post(
    "/{institution_id}/groups",
    response_model=AcademicGroupResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create an academic group (Grade, Section, Batch, Cohort)",
    tags=["Academic Groups"],
)
def create_group(
    institution_id: UUID,
    data: AcademicGroupCreate,
    context: TenantContext = Depends(require_institution_permission("group.create")),
    db: Session = Depends(get_db),
):
    service = AcademicStructureService(db)
    return service.create_group(context.institution_id, data)


@router.get(
    "/{institution_id}/groups",
    response_model=PaginatedAcademicGroupsResponse,
    status_code=status.HTTP_200_OK,
    summary="List academic groups with optional filters",
    tags=["Academic Groups"],
)
def list_groups(
    institution_id: UUID,
    parent_id: UUID | None = Query(None),
    campus_id: UUID | None = Query(None),
    department_id: UUID | None = Query(None),
    academic_year_id: UUID | None = Query(None),
    group_type: str | None = Query(None),
    status_filter: str | None = Query(None, alias="status"),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    context: TenantContext = Depends(require_institution_permission("group.read")),
    db: Session = Depends(get_db),
):
    service = AcademicStructureService(db)
    items, total = service.list_groups(
        institution_id=context.institution_id,
        parent_id=parent_id,
        campus_id=campus_id,
        department_id=department_id,
        year_id=academic_year_id,
        group_type=group_type,
        status_filter=status_filter,
        limit=limit,
        offset=offset,
        context=context,
    )
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@router.get(
    "/{institution_id}/groups/tree",
    response_model=list[AcademicGroupTreeNode],
    status_code=status.HTTP_200_OK,
    summary="Get full nested hierarchy tree of academic groups",
    tags=["Academic Groups"],
)
def get_group_tree(
    institution_id: UUID,
    context: TenantContext = Depends(require_institution_permission("group.read")),
    db: Session = Depends(get_db),
):
    service = AcademicStructureService(db)
    return service.get_group_tree(context.institution_id, context=context)


@router.get(
    "/{institution_id}/groups/{group_id}",
    response_model=AcademicGroupResponse,
    status_code=status.HTTP_200_OK,
    summary="Get academic group details",
    tags=["Academic Groups"],
)
def get_group(
    institution_id: UUID,
    group_id: UUID,
    context: TenantContext = Depends(require_institution_permission("group.read")),
    db: Session = Depends(get_db),
):
    service = AcademicStructureService(db)
    return service.get_group(context.institution_id, group_id)


@router.patch(
    "/{institution_id}/groups/{group_id}",
    response_model=AcademicGroupResponse,
    status_code=status.HTTP_200_OK,
    summary="Update academic group details",
    tags=["Academic Groups"],
)
def update_group(
    institution_id: UUID,
    group_id: UUID,
    data: AcademicGroupUpdate,
    context: TenantContext = Depends(require_institution_permission("group.update")),
    db: Session = Depends(get_db),
):
    service = AcademicStructureService(db)
    return service.update_group(context.institution_id, group_id, data)


@router.delete(
    "/{institution_id}/groups/{group_id}",
    response_model=AcademicGroupResponse,
    status_code=status.HTTP_200_OK,
    summary="Archive academic group",
    tags=["Academic Groups"],
)
def archive_group(
    institution_id: UUID,
    group_id: UUID,
    context: TenantContext = Depends(require_institution_permission("group.archive")),
    db: Session = Depends(get_db),
):
    service = AcademicStructureService(db)
    return service.archive_group(context.institution_id, group_id)


@router.get(
    "/{institution_id}/groups/{group_id}/children",
    response_model=list[AcademicGroupResponse],
    status_code=status.HTTP_200_OK,
    summary="List direct child groups",
    tags=["Academic Groups"],
)
def get_child_groups(
    institution_id: UUID,
    group_id: UUID,
    context: TenantContext = Depends(require_institution_permission("group.read")),
    db: Session = Depends(get_db),
):
    service = AcademicStructureService(db)
    return service.get_child_groups(context.institution_id, group_id, context=context)


# =============================================================================
# SCOPED ROLE ASSIGNMENTS
# =============================================================================


@router.post(
    "/{institution_id}/roles/assignments",
    response_model=RoleAssignmentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Assign a scoped role (Campus Admin, Dept Head, Coordinator)",
    tags=["Scoped Roles"],
)
def assign_scoped_role(
    institution_id: UUID,
    data: RoleAssignmentCreate,
    context: TenantContext = Depends(require_institution_permission("role.assign")),
    db: Session = Depends(get_db),
):
    service = AcademicStructureService(db)
    return service.assign_scoped_role(context.institution_id, data)


@router.get(
    "/{institution_id}/roles/assignments",
    response_model=PaginatedRoleAssignmentsResponse,
    status_code=status.HTTP_200_OK,
    summary="List scoped role assignments",
    tags=["Scoped Roles"],
)
def list_role_assignments(
    institution_id: UUID,
    user_id: UUID | None = Query(None),
    campus_id: UUID | None = Query(None),
    department_id: UUID | None = Query(None),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    context: TenantContext = Depends(require_institution_permission("role.read")),
    db: Session = Depends(get_db),
):
    service = AcademicStructureService(db)
    items, total = service.list_role_assignments(
        institution_id=context.institution_id,
        user_id=user_id,
        campus_id=campus_id,
        department_id=department_id,
        limit=limit,
        offset=offset,
        context=context,
    )
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@router.delete(
    "/{institution_id}/roles/assignments/{assignment_id}",
    response_model=RoleAssignmentResponse,
    status_code=status.HTTP_200_OK,
    summary="Revoke a scoped role assignment",
    tags=["Scoped Roles"],
)
def revoke_role_assignment(
    institution_id: UUID,
    assignment_id: UUID,
    context: TenantContext = Depends(require_institution_permission("role.revoke")),
    db: Session = Depends(get_db),
):
    service = AcademicStructureService(db)
    return service.revoke_role_assignment(context.institution_id, assignment_id)
