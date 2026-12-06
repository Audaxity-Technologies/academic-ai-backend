"""Service layer for campuses, departments, academic years, terms, cohorts, and scoped roles.

Every listing here takes the caller's tenant context and resolves what that caller may
see before it queries, so the scope filter reaches the database rather than being
applied to rows that have already been fetched. Passing no context keeps the old,
unfiltered behaviour, which is what the institution-wide internal callers want; the
routes always pass one.

Academic years and terms are deliberately *not* scope-filtered. They carry no campus,
department or group of their own — they are the institution's calendar, the same for
everyone in it — so there is no scope to filter them by, and hiding them from a member
would withhold reference data rather than protect anything. Campuses, departments,
groups and role assignments are filtered, because each belongs to a scope.
"""
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.database.dependencies.institution import TenantContext
from app.services.institution_scope import VisibleScope, resolve_scope
from app.models.academic_structure import (
    AcademicGroup,
    AcademicTerm,
    AcademicYear,
    Campus,
    Department,
    InstitutionRoleAssignment,
    ROLE_ACADEMIC_COORDINATOR,
    ROLE_ACADEMIC_DIRECTOR,
    ROLE_CAMPUS_ADMIN,
    ROLE_DEPARTMENT_HEAD,
    SCOPE_CAMPUS,
    SCOPE_DEPARTMENT,
    SCOPE_GROUP,
    SCOPE_INSTITUTION,
    STATUS_ACTIVE,
    STATUS_ARCHIVED,
    STATUS_INACTIVE,
)
from app.models.institution import (
    MEMBERSHIP_ACTIVE,
    ROLE_ADMINISTRATOR,
    ROLE_OWNER,
)
from app.repositories.academic_structure_repository import AcademicStructureRepository
from app.repositories.institution_repository import InstitutionRepository
from app.schemas.academic_structure import (
    AcademicGroupCreate,
    AcademicGroupResponse,
    AcademicGroupTreeNode,
    AcademicGroupUpdate,
    AcademicTermCreate,
    AcademicTermUpdate,
    AcademicYearCreate,
    AcademicYearUpdate,
    CampusCreate,
    CampusUpdate,
    DepartmentCreate,
    DepartmentUpdate,
    RoleAssignmentCreate,
)


class AcademicStructureService:
    def __init__(self, db: Session):
        self.db = db
        self.repo = AcademicStructureRepository(db)
        self.inst_repo = InstitutionRepository(db)

    # =========================================================================
    # CAMPUSES
    # =========================================================================

    def create_campus(self, institution_id: UUID, data: CampusCreate) -> Campus:
        existing = self.repo.get_campus_by_name(institution_id, data.name)
        if existing:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Campus with name '{data.name.strip()}' already exists in this institution",
            )

        if data.code:
            existing_code = self.repo.get_campus_by_code(institution_id, data.code)
            if existing_code:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Campus with code '{data.code.strip()}' already exists in this institution",
                )

        campus = Campus(
            institution_id=institution_id,
            name=data.name.strip(),
            code=data.code.strip() if data.code else None,
            description=data.description,
            address=data.address,
            timezone=data.timezone,
            status=STATUS_ACTIVE,
        )
        self.repo.create_campus(campus)
        self.db.commit()
        self.db.refresh(campus)
        return campus

    def get_campus(self, institution_id: UUID, campus_id: UUID) -> Campus:
        campus = self.repo.get_campus_by_id(campus_id)
        if not campus or campus.institution_id != institution_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Campus not found",
            )
        return campus


    # =========================================================================
    # VISIBLE SCOPE
    # =========================================================================

    def visible_scope(self, context: TenantContext | None) -> VisibleScope:
        """What this caller may see. No context means an internal, unfiltered call."""
        if context is None:
            return VisibleScope(institution_wide=True)
        return resolve_scope(self.db, context)

    def list_campuses(
        self,
        institution_id: UUID,
        status_filter: str | None = None,
        limit: int = 20,
        offset: int = 0,
        context: TenantContext | None = None,
    ) -> tuple[list[Campus], int]:
        allowed = self.visible_scope(context).campus_filter()
        items = self.repo.list_campuses(institution_id, status=status_filter, limit=limit,
                                        offset=offset, allowed_ids=allowed)
        total = self.repo.count_campuses(institution_id, status=status_filter,
                                         allowed_ids=allowed)
        return items, total

    def update_campus(
        self,
        institution_id: UUID,
        campus_id: UUID,
        data: CampusUpdate,
    ) -> Campus:
        campus = self.get_campus(institution_id, campus_id)

        if data.name is not None:
            name_clean = data.name.strip()
            if not name_clean:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Campus name cannot be blank",
                )
            existing = self.repo.get_campus_by_name(institution_id, name_clean)
            if existing and existing.id != campus_id:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Campus with name '{name_clean}' already exists in this institution",
                )
            campus.name = name_clean

        if data.code is not None:
            code_clean = data.code.strip() if data.code else None
            if code_clean:
                existing_code = self.repo.get_campus_by_code(institution_id, code_clean)
                if existing_code and existing_code.id != campus_id:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=f"Campus with code '{code_clean}' already exists in this institution",
                    )
            campus.code = code_clean

        if data.description is not None:
            campus.description = data.description
        if data.address is not None:
            campus.address = data.address
        if data.timezone is not None:
            campus.timezone = data.timezone
        if data.status is not None:
            campus.status = data.status

        self.repo.update_campus(campus)
        self.db.commit()
        self.db.refresh(campus)
        return campus

    def archive_campus(self, institution_id: UUID, campus_id: UUID) -> Campus:
        campus = self.get_campus(institution_id, campus_id)
        campus.status = STATUS_ARCHIVED
        self.repo.update_campus(campus)
        self.db.commit()
        self.db.refresh(campus)
        return campus

    # =========================================================================
    # DEPARTMENTS
    # =========================================================================

    def create_department(self, institution_id: UUID, data: DepartmentCreate) -> Department:
        if data.campus_id is not None:
            campus = self.repo.get_campus_by_id(data.campus_id)
            if not campus or campus.institution_id != institution_id:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Department campus does not belong to this institution",
                )

        existing = self.repo.get_department_by_name(
            institution_id=institution_id,
            name=data.name,
            campus_id=data.campus_id,
        )
        if existing:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Department with name '{data.name.strip()}' already exists in this scope",
            )

        dept = Department(
            institution_id=institution_id,
            campus_id=data.campus_id,
            name=data.name.strip(),
            code=data.code.strip() if data.code else None,
            description=data.description,
            status=STATUS_ACTIVE,
        )
        self.repo.create_department(dept)
        self.db.commit()
        self.db.refresh(dept)
        return dept

    def get_department(self, institution_id: UUID, dept_id: UUID) -> Department:
        dept = self.repo.get_department_by_id(dept_id)
        if not dept or dept.institution_id != institution_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Department not found",
            )
        return dept

    def list_departments(
        self,
        institution_id: UUID,
        campus_id: UUID | None = None,
        status_filter: str | None = None,
        limit: int = 20,
        offset: int = 0,
        context: TenantContext | None = None,
    ) -> tuple[list[Department], int]:
        allowed = self.visible_scope(context).department_filter()
        items = self.repo.list_departments(
            institution_id=institution_id,
            campus_id=campus_id,
            status=status_filter,
            limit=limit,
            offset=offset,
            allowed_ids=allowed,
        )
        total = self.repo.count_departments(
            institution_id=institution_id,
            campus_id=campus_id,
            status=status_filter,
            allowed_ids=allowed,
        )
        return items, total

    def update_department(
        self,
        institution_id: UUID,
        dept_id: UUID,
        data: DepartmentUpdate,
    ) -> Department:
        dept = self.get_department(institution_id, dept_id)

        if data.campus_id is not None:
            campus = self.repo.get_campus_by_id(data.campus_id)
            if not campus or campus.institution_id != institution_id:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Campus does not belong to this institution",
                )
            dept.campus_id = data.campus_id

        if data.name is not None:
            name_clean = data.name.strip()
            if not name_clean:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Department name cannot be blank",
                )
            dept.name = name_clean

        if data.code is not None:
            dept.code = data.code.strip() if data.code else None
        if data.description is not None:
            dept.description = data.description
        if data.status is not None:
            dept.status = data.status

        self.repo.update_department(dept)
        self.db.commit()
        self.db.refresh(dept)
        return dept

    def archive_department(self, institution_id: UUID, dept_id: UUID) -> Department:
        dept = self.get_department(institution_id, dept_id)
        dept.status = STATUS_ARCHIVED
        self.repo.update_department(dept)
        self.db.commit()
        self.db.refresh(dept)
        return dept

    # =========================================================================
    # ACADEMIC YEARS
    # =========================================================================

    def create_academic_year(self, institution_id: UUID, data: AcademicYearCreate) -> AcademicYear:
        if data.start_date >= data.end_date:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="start_date must be before end_date",
            )

        existing = self.repo.get_academic_year_by_name(institution_id, data.name)
        if existing:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Academic year with name '{data.name.strip()}' already exists",
            )

        if data.is_current:
            self.repo.unset_all_current_years(institution_id)

        year = AcademicYear(
            institution_id=institution_id,
            name=data.name.strip(),
            code=data.code.strip() if data.code else None,
            start_date=data.start_date,
            end_date=data.end_date,
            status=data.status,
            is_current=data.is_current,
        )
        self.repo.create_academic_year(year)
        self.db.commit()
        self.db.refresh(year)
        return year

    def get_academic_year(self, institution_id: UUID, year_id: UUID) -> AcademicYear:
        year = self.repo.get_academic_year_by_id(year_id)
        if not year or year.institution_id != institution_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Academic year not found",
            )
        return year

    def list_academic_years(
        self,
        institution_id: UUID,
        status_filter: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[AcademicYear], int]:
        items = self.repo.list_academic_years(institution_id, status=status_filter, limit=limit, offset=offset)
        total = self.repo.count_academic_years(institution_id, status=status_filter)
        return items, total

    def update_academic_year(
        self,
        institution_id: UUID,
        year_id: UUID,
        data: AcademicYearUpdate,
    ) -> AcademicYear:
        year = self.get_academic_year(institution_id, year_id)

        start = data.start_date if data.start_date is not None else year.start_date
        end = data.end_date if data.end_date is not None else year.end_date
        if start >= end:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="start_date must be before end_date",
            )

        if data.name is not None:
            name_clean = data.name.strip()
            if not name_clean:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Academic year name cannot be blank",
                )
            existing = self.repo.get_academic_year_by_name(institution_id, name_clean)
            if existing and existing.id != year_id:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Academic year with name '{name_clean}' already exists",
                )
            year.name = name_clean

        if data.code is not None:
            year.code = data.code.strip() if data.code else None
        if data.start_date is not None:
            year.start_date = data.start_date
        if data.end_date is not None:
            year.end_date = data.end_date
        if data.status is not None:
            year.status = data.status
        if data.is_current is not None:
            if data.is_current:
                self.repo.unset_all_current_years(institution_id)
            year.is_current = data.is_current

        self.repo.update_academic_year(year)
        self.db.commit()
        self.db.refresh(year)
        return year

    def set_current_academic_year(self, institution_id: UUID, year_id: UUID) -> AcademicYear:
        year = self.get_academic_year(institution_id, year_id)
        self.repo.unset_all_current_years(institution_id)
        year.is_current = True
        self.repo.update_academic_year(year)
        self.db.commit()
        self.db.refresh(year)
        return year

    # =========================================================================
    # ACADEMIC TERMS
    # =========================================================================

    def create_academic_term(
        self,
        institution_id: UUID,
        academic_year_id: UUID,
        data: AcademicTermCreate,
    ) -> AcademicTerm:
        year = self.get_academic_year(institution_id, academic_year_id)

        if data.start_date >= data.end_date:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="start_date must be before end_date",
            )

        # Validate term dates fall within academic year
        if data.start_date < year.start_date or data.end_date > year.end_date:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Term dates ({data.start_date} to {data.end_date}) must fall within academic year dates ({year.start_date} to {year.end_date})",
            )

        existing = self.repo.get_academic_term_by_name(academic_year_id, data.name)
        if existing:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Term with name '{data.name.strip()}' already exists in this academic year",
            )

        term = AcademicTerm(
            institution_id=institution_id,
            academic_year_id=academic_year_id,
            name=data.name.strip(),
            code=data.code.strip() if data.code else None,
            term_type=data.term_type,
            sequence_number=data.sequence_number,
            start_date=data.start_date,
            end_date=data.end_date,
            status=data.status,
        )
        self.repo.create_academic_term(term)
        self.db.commit()
        self.db.refresh(term)
        return term

    def get_academic_term(
        self,
        institution_id: UUID,
        academic_year_id: UUID,
        term_id: UUID,
    ) -> AcademicTerm:
        term = self.repo.get_academic_term_by_id(term_id)
        if not term or term.institution_id != institution_id or term.academic_year_id != academic_year_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Academic term not found in this academic year",
            )
        return term

    def list_academic_terms(
        self,
        institution_id: UUID,
        academic_year_id: UUID,
        status_filter: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[AcademicTerm], int]:
        # Validate year exists in institution
        self.get_academic_year(institution_id, academic_year_id)
        items = self.repo.list_academic_terms(academic_year_id, status=status_filter, limit=limit, offset=offset)
        total = self.repo.count_academic_terms(academic_year_id, status=status_filter)
        return items, total

    def update_academic_term(
        self,
        institution_id: UUID,
        academic_year_id: UUID,
        term_id: UUID,
        data: AcademicTermUpdate,
    ) -> AcademicTerm:
        term = self.get_academic_term(institution_id, academic_year_id, term_id)
        year = self.get_academic_year(institution_id, academic_year_id)

        start = data.start_date if data.start_date is not None else term.start_date
        end = data.end_date if data.end_date is not None else term.end_date
        if start >= end:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="start_date must be before end_date",
            )

        if start < year.start_date or end > year.end_date:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Term dates must fall within academic year dates ({year.start_date} to {year.end_date})",
            )

        if data.name is not None:
            name_clean = data.name.strip()
            existing = self.repo.get_academic_term_by_name(academic_year_id, name_clean)
            if existing and existing.id != term_id:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Term with name '{name_clean}' already exists in this academic year",
                )
            term.name = name_clean

        if data.code is not None:
            term.code = data.code.strip() if data.code else None
        if data.term_type is not None:
            term.term_type = data.term_type
        if data.sequence_number is not None:
            term.sequence_number = data.sequence_number
        if data.start_date is not None:
            term.start_date = data.start_date
        if data.end_date is not None:
            term.end_date = data.end_date
        if data.status is not None:
            term.status = data.status

        self.repo.update_academic_term(term)
        self.db.commit()
        self.db.refresh(term)
        return term

    def archive_academic_term(
        self,
        institution_id: UUID,
        academic_year_id: UUID,
        term_id: UUID,
    ) -> AcademicTerm:
        term = self.get_academic_term(institution_id, academic_year_id, term_id)
        term.status = STATUS_ARCHIVED
        self.repo.update_academic_term(term)
        self.db.commit()
        self.db.refresh(term)
        return term

    # =========================================================================
    # ACADEMIC GROUPS & HIERARCHY
    # =========================================================================

    def _validate_group_references(
        self,
        institution_id: UUID,
        campus_id: UUID | None,
        department_id: UUID | None,
        academic_year_id: UUID | None,
        academic_term_id: UUID | None,
        parent_group_id: UUID | None,
        target_group_id: UUID | None = None,
    ) -> None:
        """Validate foreign keys and hierarchy integrity."""
        if campus_id is not None:
            c = self.repo.get_campus_by_id(campus_id)
            if not c or c.institution_id != institution_id:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Referenced campus does not belong to this institution",
                )

        if department_id is not None:
            d = self.repo.get_department_by_id(department_id)
            if not d or d.institution_id != institution_id:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Referenced department does not belong to this institution",
                )

        if academic_year_id is not None:
            y = self.repo.get_academic_year_by_id(academic_year_id)
            if not y or y.institution_id != institution_id:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Referenced academic year does not belong to this institution",
                )

        if academic_term_id is not None:
            t = self.repo.get_academic_term_by_id(academic_term_id)
            if not t or t.institution_id != institution_id:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Referenced academic term does not belong to this institution",
                )
            if academic_year_id is not None and t.academic_year_id != academic_year_id:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Referenced academic term does not belong to the selected academic year",
                )

        # Hierarchy & cycle checks
        if parent_group_id is not None:
            if target_group_id is not None and parent_group_id == target_group_id:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Academic group cannot be its own parent",
                )
            parent = self.repo.get_group_by_id(parent_group_id)
            if not parent or parent.institution_id != institution_id:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Parent group does not belong to this institution",
                )

            # Cycle and depth detection
            depth = 1
            curr = parent
            visited = {target_group_id} if target_group_id else set()
            while curr is not None:
                if curr.id in visited:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        detail="Circular hierarchy detected in academic groups",
                    )
                visited.add(curr.id)
                depth += 1
                if depth > 10:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        detail="Maximum hierarchy nesting depth exceeded (limit: 10)",
                    )
                if curr.parent_group_id:
                    curr = self.repo.get_group_by_id(curr.parent_group_id)
                else:
                    curr = None

    def create_group(self, institution_id: UUID, data: AcademicGroupCreate) -> AcademicGroup:
        self._validate_group_references(
            institution_id=institution_id,
            campus_id=data.campus_id,
            department_id=data.department_id,
            academic_year_id=data.academic_year_id,
            academic_term_id=data.academic_term_id,
            parent_group_id=data.parent_group_id,
        )

        group = AcademicGroup(
            institution_id=institution_id,
            campus_id=data.campus_id,
            department_id=data.department_id,
            academic_year_id=data.academic_year_id,
            academic_term_id=data.academic_term_id,
            parent_group_id=data.parent_group_id,
            name=data.name.strip(),
            code=data.code.strip() if data.code else None,
            group_type=data.group_type.strip().lower(),
            description=data.description,
            capacity=data.capacity,
            metadata_json=data.metadata_json or {},
            status=STATUS_ACTIVE,
        )
        self.repo.create_group(group)
        self.db.commit()
        self.db.refresh(group)
        return group

    def get_group(self, institution_id: UUID, group_id: UUID) -> AcademicGroup:
        group = self.repo.get_group_by_id(group_id)
        if not group or group.institution_id != institution_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Academic group not found",
            )
        return group

    def list_groups(
        self,
        institution_id: UUID,
        parent_id: UUID | None = None,
        campus_id: UUID | None = None,
        department_id: UUID | None = None,
        year_id: UUID | None = None,
        group_type: str | None = None,
        status_filter: str | None = None,
        limit: int = 20,
        offset: int = 0,
        context: TenantContext | None = None,
    ) -> tuple[list[AcademicGroup], int]:
        allowed = self.visible_scope(context).group_filter()
        items = self.repo.list_groups(
            institution_id=institution_id,
            parent_id=parent_id,
            campus_id=campus_id,
            department_id=department_id,
            year_id=year_id,
            group_type=group_type,
            status=status_filter,
            limit=limit,
            offset=offset,
            allowed_ids=allowed,
        )
        total = self.repo.count_groups(
            institution_id=institution_id,
            parent_id=parent_id,
            campus_id=campus_id,
            department_id=department_id,
            year_id=year_id,
            group_type=group_type,
            status=status_filter,
            allowed_ids=allowed,
        )
        return items, total

    def get_child_groups(self, institution_id: UUID, parent_id: UUID,
                         context: TenantContext | None = None) -> list[AcademicGroup]:
        scope = self.visible_scope(context)
        allowed = scope.group_filter()
        # The parent itself must be visible before its children are listed, so a
        # guessed identifier cannot be used to enumerate a subtree.
        if allowed is not None and parent_id not in allowed:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail='Academic group not found',
            )
        self.get_group(institution_id, parent_id)
        return self.repo.get_child_groups(parent_id, allowed_ids=allowed)

    def get_group_tree(self, institution_id: UUID,
                       context: TenantContext | None = None) -> list[AcademicGroupTreeNode]:
        """Construct a nested tree of academic groups starting from root groups.

        The tree is built only from the groups this caller may see. A group whose
        parent is invisible becomes a root of the caller's view rather than being
        dropped, so a coordinator sees their own subtree intact without learning
        anything about what sits above it.
        """
        allowed = self.visible_scope(context).group_filter()
        all_groups = self.repo.get_all_institution_groups(institution_id,
                                                          allowed_ids=allowed)

        # Build lookup and children mapping
        nodes_by_id = {g.id: AcademicGroupTreeNode.model_validate(g) for g in all_groups}
        children_map: dict[UUID, list[AcademicGroupTreeNode]] = {g.id: [] for g in all_groups}

        root_nodes: list[AcademicGroupTreeNode] = []
        for g in all_groups:
            node = nodes_by_id[g.id]
            if g.parent_group_id and g.parent_group_id in nodes_by_id:
                children_map[g.parent_group_id].append(node)
            else:
                root_nodes.append(node)

        # Attach children recursively
        for g_id, children in children_map.items():
            nodes_by_id[g_id].children = children

        return root_nodes

    def update_group(
        self,
        institution_id: UUID,
        group_id: UUID,
        data: AcademicGroupUpdate,
    ) -> AcademicGroup:
        group = self.get_group(institution_id, group_id)

        parent_id = data.parent_group_id if data.parent_group_id is not None else group.parent_group_id
        campus_id = data.campus_id if data.campus_id is not None else group.campus_id
        dept_id = data.department_id if data.department_id is not None else group.department_id
        year_id = data.academic_year_id if data.academic_year_id is not None else group.academic_year_id
        term_id = data.academic_term_id if data.academic_term_id is not None else group.academic_term_id

        self._validate_group_references(
            institution_id=institution_id,
            campus_id=campus_id,
            department_id=dept_id,
            academic_year_id=year_id,
            academic_term_id=term_id,
            parent_group_id=parent_id,
            target_group_id=group_id,
        )

        if data.name is not None:
            name_clean = data.name.strip()
            if not name_clean:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Group name cannot be blank",
                )
            group.name = name_clean

        if data.code is not None:
            group.code = data.code.strip() if data.code else None
        if data.group_type is not None:
            group.group_type = data.group_type.strip().lower()
        if data.parent_group_id is not None:
            group.parent_group_id = data.parent_group_id
        if data.campus_id is not None:
            group.campus_id = data.campus_id
        if data.department_id is not None:
            group.department_id = data.department_id
        if data.academic_year_id is not None:
            group.academic_year_id = data.academic_year_id
        if data.academic_term_id is not None:
            group.academic_term_id = data.academic_term_id
        if data.description is not None:
            group.description = data.description
        if data.capacity is not None:
            group.capacity = data.capacity
        if data.status is not None:
            group.status = data.status
        if data.metadata_json is not None:
            group.metadata_json = data.metadata_json

        self.repo.update_group(group)
        self.db.commit()
        self.db.refresh(group)
        return group

    def archive_group(self, institution_id: UUID, group_id: UUID) -> AcademicGroup:
        group = self.get_group(institution_id, group_id)
        group.status = STATUS_ARCHIVED
        self.repo.update_group(group)
        self.db.commit()
        self.db.refresh(group)
        return group

    # =========================================================================
    # SCOPED ROLE ASSIGNMENTS
    # =========================================================================

    def assign_scoped_role(
        self,
        institution_id: UUID,
        data: RoleAssignmentCreate,
    ) -> InstitutionRoleAssignment:
        membership = self.inst_repo.get_membership(institution_id, data.user_id)
        if not membership:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User does not have an active membership in this institution",
            )
        # The message above always promised this check; it was not being made. A
        # suspended member must not be handed a scoped role that would take effect the
        # moment their membership is restored.
        if membership.status != MEMBERSHIP_ACTIVE:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Cannot assign a role: membership is {membership.status}",
            )

        # Validate scope parameters
        if data.scope_type == SCOPE_CAMPUS:
            if not data.campus_id:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="campus_id is required for campus-scoped role assignment",
                )
            campus = self.repo.get_campus_by_id(data.campus_id)
            if not campus or campus.institution_id != institution_id:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Campus does not belong to this institution",
                )

        elif data.scope_type == SCOPE_DEPARTMENT:
            if not data.department_id:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="department_id is required for department-scoped role assignment",
                )
            dept = self.repo.get_department_by_id(data.department_id)
            if not dept or dept.institution_id != institution_id:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Department does not belong to this institution",
                )

        elif data.scope_type == SCOPE_GROUP:
            if not data.academic_group_id:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="academic_group_id is required for group-scoped role assignment",
                )
            group = self.repo.get_group_by_id(data.academic_group_id)
            if not group or group.institution_id != institution_id:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Academic group does not belong to this institution",
                )

        assignment = InstitutionRoleAssignment(
            institution_id=institution_id,
            user_id=data.user_id,
            membership_id=membership.id,
            role=data.role,
            scope_type=data.scope_type,
            campus_id=data.campus_id,
            department_id=data.department_id,
            academic_group_id=data.academic_group_id,
            status=STATUS_ACTIVE,
        )
        self.repo.create_role_assignment(assignment)
        self.db.commit()
        self.db.refresh(assignment)
        return assignment

    def list_role_assignments(
        self,
        institution_id: UUID,
        user_id: UUID | None = None,
        campus_id: UUID | None = None,
        department_id: UUID | None = None,
        limit: int = 20,
        offset: int = 0,
        context: TenantContext | None = None,
    ) -> tuple[list[InstitutionRoleAssignment], int]:
        # Who may read whose assignments: an institution-wide caller sees them all;
        # anyone else sees only their own, so the role map of the institution is not
        # readable from inside a single campus.
        if context is not None and not self.visible_scope(context).institution_wide:
            user_id = context.user_id
        items = self.repo.list_role_assignments(
            institution_id=institution_id,
            user_id=user_id,
            campus_id=campus_id,
            department_id=department_id,
            limit=limit,
            offset=offset,
        )
        total = self.repo.count_role_assignments(
            institution_id=institution_id,
            user_id=user_id,
            campus_id=campus_id,
            department_id=department_id,
        )
        return items, total

    def revoke_role_assignment(
        self,
        institution_id: UUID,
        assignment_id: UUID,
    ) -> InstitutionRoleAssignment:
        assignment = self.repo.get_role_assignment_by_id(assignment_id)
        if not assignment or assignment.institution_id != institution_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Role assignment not found",
            )
        assignment.status = "revoked"
        self.repo.update_role_assignment(assignment)
        self.db.commit()
        self.db.refresh(assignment)
        return assignment

    # =========================================================================
    # SCOPED AUTHORIZATION ENFORCEMENT
    # =========================================================================

    def validate_campus_access(
        self,
        context: TenantContext,
        campus_id: UUID,
        operation: str = "read",
    ) -> None:
        """Deny-by-default scope validation for campus operations."""
        if context.role in (ROLE_OWNER, ROLE_ADMINISTRATOR):
            return

        assignments = self.repo.get_active_user_role_assignments(context.institution_id, context.user_id)
        for a in assignments:
            if a.role in (ROLE_ACADEMIC_DIRECTOR,):
                if operation in ("read",):
                    return
            if a.role == ROLE_CAMPUS_ADMIN and a.campus_id == campus_id:
                return

        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have administrative permissions for this campus",
        )

    def validate_department_access(
        self,
        context: TenantContext,
        dept_id: UUID,
        operation: str = "read",
    ) -> None:
        """Deny-by-default scope validation for department operations."""
        if context.role in (ROLE_OWNER, ROLE_ADMINISTRATOR):
            return

        dept = self.get_department(context.institution_id, dept_id)
        assignments = self.repo.get_active_user_role_assignments(context.institution_id, context.user_id)
        for a in assignments:
            if a.role == ROLE_ACADEMIC_DIRECTOR:
                return
            if a.role == ROLE_DEPARTMENT_HEAD and a.department_id == dept_id:
                return
            if a.role == ROLE_CAMPUS_ADMIN and dept.campus_id and a.campus_id == dept.campus_id:
                return

        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have administrative permissions for this department",
        )
