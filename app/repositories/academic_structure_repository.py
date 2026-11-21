"""Repository layer for campuses, departments, academic years, terms, cohorts, and scoped roles."""
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, selectinload

from app.models.academic_structure import (
    AcademicGroup,
    AcademicTerm,
    AcademicYear,
    Campus,
    Department,
    InstitutionRoleAssignment,
    STATUS_ACTIVE,
)


def _scoped(stmt, column, allowed):
    """Restrict a query to the ids a member may see.

    `None` means no restriction (institution-wide). An empty set means the member may
    see nothing, which must produce no rows rather than every row — so it is applied as
    an impossible `IN ()` rather than skipped.
    """
    if allowed is None:
        return stmt
    return stmt.where(column.in_(list(allowed)))


class AcademicStructureRepository:
    def __init__(self, db: Session):
        self.db = db

    # --- Campuses ---

    def create_campus(self, campus: Campus) -> Campus:
        self.db.add(campus)
        self.db.flush()
        return campus

    def get_campus_by_id(self, campus_id: UUID) -> Campus | None:
        stmt = select(Campus).where(Campus.id == campus_id)
        return self.db.scalar(stmt)

    def get_campus_by_name(self, institution_id: UUID, name: str) -> Campus | None:
        stmt = select(Campus).where(
            Campus.institution_id == institution_id,
            func.lower(Campus.name) == name.lower().strip(),
        )
        return self.db.scalar(stmt)

    def get_campus_by_code(self, institution_id: UUID, code: str) -> Campus | None:
        stmt = select(Campus).where(
            Campus.institution_id == institution_id,
            func.lower(Campus.code) == code.lower().strip(),
        )
        return self.db.scalar(stmt)

    def list_campuses(
        self,
        institution_id: UUID,
        status: str | None = None,
        limit: int = 20,
        offset: int = 0,
        allowed_ids=None,
    ) -> list[Campus]:
        stmt = select(Campus).where(Campus.institution_id == institution_id)
        if status:
            stmt = stmt.where(Campus.status == status)
        # Scope is applied before LIMIT and OFFSET, so an unauthorised campus cannot
        # surface on a later page.
        stmt = _scoped(stmt, Campus.id, allowed_ids)
        stmt = stmt.order_by(Campus.name.asc()).limit(limit).offset(offset)
        return list(self.db.scalars(stmt).all())

    def count_campuses(self, institution_id: UUID, status: str | None = None,
                       allowed_ids=None) -> int:
        stmt = select(func.count(Campus.id)).where(Campus.institution_id == institution_id)
        if status:
            stmt = stmt.where(Campus.status == status)
        # The same filter as the listing, so the total never describes more rows than
        # the caller is allowed to see.
        stmt = _scoped(stmt, Campus.id, allowed_ids)
        return self.db.scalar(stmt) or 0

    def update_campus(self, campus: Campus) -> Campus:
        self.db.flush()
        self.db.refresh(campus)
        return campus

    # --- Departments ---

    def create_department(self, dept: Department) -> Department:
        self.db.add(dept)
        self.db.flush()
        return dept

    def get_department_by_id(self, dept_id: UUID) -> Department | None:
        stmt = select(Department).where(Department.id == dept_id)
        return self.db.scalar(stmt)

    def get_department_by_name(
        self,
        institution_id: UUID,
        name: str,
        campus_id: UUID | None = None,
    ) -> Department | None:
        stmt = select(Department).where(
            Department.institution_id == institution_id,
            func.lower(Department.name) == name.lower().strip(),
        )
        if campus_id is not None:
            stmt = stmt.where(Department.campus_id == campus_id)
        else:
            stmt = stmt.where(Department.campus_id.is_(None))
        return self.db.scalar(stmt)

    def list_departments(
        self,
        institution_id: UUID,
        campus_id: UUID | None = None,
        status: str | None = None,
        limit: int = 20,
        offset: int = 0,
        allowed_ids=None,
    ) -> list[Department]:
        stmt = select(Department).where(Department.institution_id == institution_id)
        if campus_id is not None:
            stmt = stmt.where(Department.campus_id == campus_id)
        if status:
            stmt = stmt.where(Department.status == status)
        stmt = _scoped(stmt, Department.id, allowed_ids)
        stmt = stmt.order_by(Department.name.asc()).limit(limit).offset(offset)
        return list(self.db.scalars(stmt).all())

    def count_departments(
        self,
        institution_id: UUID,
        campus_id: UUID | None = None,
        status: str | None = None,
        allowed_ids=None,
    ) -> int:
        stmt = select(func.count(Department.id)).where(Department.institution_id == institution_id)
        if campus_id is not None:
            stmt = stmt.where(Department.campus_id == campus_id)
        if status:
            stmt = stmt.where(Department.status == status)
        stmt = _scoped(stmt, Department.id, allowed_ids)
        return self.db.scalar(stmt) or 0

    def update_department(self, dept: Department) -> Department:
        self.db.flush()
        self.db.refresh(dept)
        return dept

    # --- Academic Years ---

    def create_academic_year(self, year: AcademicYear) -> AcademicYear:
        self.db.add(year)
        self.db.flush()
        return year

    def get_academic_year_by_id(self, year_id: UUID) -> AcademicYear | None:
        stmt = select(AcademicYear).where(AcademicYear.id == year_id)
        return self.db.scalar(stmt)

    def get_academic_year_by_name(self, institution_id: UUID, name: str) -> AcademicYear | None:
        stmt = select(AcademicYear).where(
            AcademicYear.institution_id == institution_id,
            func.lower(AcademicYear.name) == name.lower().strip(),
        )
        return self.db.scalar(stmt)

    def get_current_academic_year(self, institution_id: UUID) -> AcademicYear | None:
        stmt = select(AcademicYear).where(
            AcademicYear.institution_id == institution_id,
            AcademicYear.is_current.is_(True),
        )
        return self.db.scalar(stmt)

    def list_academic_years(
        self,
        institution_id: UUID,
        status: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> list[AcademicYear]:
        stmt = select(AcademicYear).where(AcademicYear.institution_id == institution_id)
        if status:
            stmt = stmt.where(AcademicYear.status == status)
        stmt = stmt.order_by(AcademicYear.start_date.desc()).limit(limit).offset(offset)
        return list(self.db.scalars(stmt).all())

    def count_academic_years(self, institution_id: UUID, status: str | None = None) -> int:
        stmt = select(func.count(AcademicYear.id)).where(AcademicYear.institution_id == institution_id)
        if status:
            stmt = stmt.where(AcademicYear.status == status)
        return self.db.scalar(stmt) or 0

    def update_academic_year(self, year: AcademicYear) -> AcademicYear:
        self.db.flush()
        self.db.refresh(year)
        return year

    def unset_all_current_years(self, institution_id: UUID) -> None:
        stmt = (
            update(AcademicYear)
            .where(
                AcademicYear.institution_id == institution_id,
                AcademicYear.is_current.is_(True),
            )
            .values(is_current=False)
        )
        self.db.execute(stmt)
        self.db.flush()

    # --- Academic Terms ---

    def create_academic_term(self, term: AcademicTerm) -> AcademicTerm:
        self.db.add(term)
        self.db.flush()
        return term

    def get_academic_term_by_id(self, term_id: UUID) -> AcademicTerm | None:
        stmt = select(AcademicTerm).where(AcademicTerm.id == term_id)
        return self.db.scalar(stmt)

    def get_academic_term_by_name(self, academic_year_id: UUID, name: str) -> AcademicTerm | None:
        stmt = select(AcademicTerm).where(
            AcademicTerm.academic_year_id == academic_year_id,
            func.lower(AcademicTerm.name) == name.lower().strip(),
        )
        return self.db.scalar(stmt)

    def list_academic_terms(
        self,
        academic_year_id: UUID,
        status: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> list[AcademicTerm]:
        stmt = select(AcademicTerm).where(AcademicTerm.academic_year_id == academic_year_id)
        if status:
            stmt = stmt.where(AcademicTerm.status == status)
        stmt = stmt.order_by(AcademicTerm.sequence_number.asc()).limit(limit).offset(offset)
        return list(self.db.scalars(stmt).all())

    def count_academic_terms(self, academic_year_id: UUID, status: str | None = None) -> int:
        stmt = select(func.count(AcademicTerm.id)).where(AcademicTerm.academic_year_id == academic_year_id)
        if status:
            stmt = stmt.where(AcademicTerm.status == status)
        return self.db.scalar(stmt) or 0

    def update_academic_term(self, term: AcademicTerm) -> AcademicTerm:
        self.db.flush()
        self.db.refresh(term)
        return term

    # --- Academic Groups ---

    def create_group(self, group: AcademicGroup) -> AcademicGroup:
        self.db.add(group)
        self.db.flush()
        return group

    def get_group_by_id(self, group_id: UUID) -> AcademicGroup | None:
        stmt = select(AcademicGroup).where(AcademicGroup.id == group_id)
        return self.db.scalar(stmt)

    def list_groups(
        self,
        institution_id: UUID,
        parent_id: UUID | None = None,
        campus_id: UUID | None = None,
        department_id: UUID | None = None,
        year_id: UUID | None = None,
        group_type: str | None = None,
        status: str | None = None,
        limit: int = 20,
        offset: int = 0,
        allowed_ids=None,
    ) -> list[AcademicGroup]:
        stmt = select(AcademicGroup).where(AcademicGroup.institution_id == institution_id)
        if parent_id is not None:
            stmt = stmt.where(AcademicGroup.parent_group_id == parent_id)
        if campus_id is not None:
            stmt = stmt.where(AcademicGroup.campus_id == campus_id)
        if department_id is not None:
            stmt = stmt.where(AcademicGroup.department_id == department_id)
        if year_id is not None:
            stmt = stmt.where(AcademicGroup.academic_year_id == year_id)
        if group_type:
            stmt = stmt.where(AcademicGroup.group_type == group_type)
        if status:
            stmt = stmt.where(AcademicGroup.status == status)
        stmt = _scoped(stmt, AcademicGroup.id, allowed_ids)
        stmt = stmt.order_by(AcademicGroup.name.asc()).limit(limit).offset(offset)
        return list(self.db.scalars(stmt).all())

    def count_groups(
        self,
        institution_id: UUID,
        parent_id: UUID | None = None,
        campus_id: UUID | None = None,
        department_id: UUID | None = None,
        year_id: UUID | None = None,
        group_type: str | None = None,
        status: str | None = None,
        allowed_ids=None,
    ) -> int:
        stmt = select(func.count(AcademicGroup.id)).where(AcademicGroup.institution_id == institution_id)
        if parent_id is not None:
            stmt = stmt.where(AcademicGroup.parent_group_id == parent_id)
        if campus_id is not None:
            stmt = stmt.where(AcademicGroup.campus_id == campus_id)
        if department_id is not None:
            stmt = stmt.where(AcademicGroup.department_id == department_id)
        if year_id is not None:
            stmt = stmt.where(AcademicGroup.academic_year_id == year_id)
        if group_type:
            stmt = stmt.where(AcademicGroup.group_type == group_type)
        if status:
            stmt = stmt.where(AcademicGroup.status == status)
        stmt = _scoped(stmt, AcademicGroup.id, allowed_ids)
        return self.db.scalar(stmt) or 0

    def get_child_groups(self, parent_id: UUID, allowed_ids=None) -> list[AcademicGroup]:
        stmt = select(AcademicGroup).where(AcademicGroup.parent_group_id == parent_id)
        # A tree walk is a list too: children the caller may not see are excluded in
        # SQL rather than being fetched and hidden afterwards.
        stmt = _scoped(stmt, AcademicGroup.id, allowed_ids)
        stmt = stmt.order_by(AcademicGroup.name.asc())
        return list(self.db.scalars(stmt).all())

    def get_all_institution_groups(self, institution_id: UUID,
                                   allowed_ids=None) -> list[AcademicGroup]:
        stmt = select(AcademicGroup).where(AcademicGroup.institution_id == institution_id)
        # The tree is assembled from these rows, so a group the caller may not see must
        # never be fetched here — filtering the finished tree would be too late.
        stmt = _scoped(stmt, AcademicGroup.id, allowed_ids)
        stmt = stmt.order_by(AcademicGroup.name.asc())
        return list(self.db.scalars(stmt).all())

    def update_group(self, group: AcademicGroup) -> AcademicGroup:
        self.db.flush()
        self.db.refresh(group)
        return group

    # --- Scoped Role Assignments ---

    def create_role_assignment(self, assignment: InstitutionRoleAssignment) -> InstitutionRoleAssignment:
        self.db.add(assignment)
        self.db.flush()
        return assignment

    def get_role_assignment_by_id(self, assignment_id: UUID) -> InstitutionRoleAssignment | None:
        stmt = select(InstitutionRoleAssignment).where(InstitutionRoleAssignment.id == assignment_id)
        return self.db.scalar(stmt)

    def list_role_assignments(
        self,
        institution_id: UUID,
        user_id: UUID | None = None,
        campus_id: UUID | None = None,
        department_id: UUID | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> list[InstitutionRoleAssignment]:
        stmt = select(InstitutionRoleAssignment).where(InstitutionRoleAssignment.institution_id == institution_id)
        if user_id is not None:
            stmt = stmt.where(InstitutionRoleAssignment.user_id == user_id)
        if campus_id is not None:
            stmt = stmt.where(InstitutionRoleAssignment.campus_id == campus_id)
        if department_id is not None:
            stmt = stmt.where(InstitutionRoleAssignment.department_id == department_id)
        stmt = stmt.order_by(InstitutionRoleAssignment.created_at.desc()).limit(limit).offset(offset)
        return list(self.db.scalars(stmt).all())

    def count_role_assignments(
        self,
        institution_id: UUID,
        user_id: UUID | None = None,
        campus_id: UUID | None = None,
        department_id: UUID | None = None,
    ) -> int:
        stmt = select(func.count(InstitutionRoleAssignment.id)).where(InstitutionRoleAssignment.institution_id == institution_id)
        if user_id is not None:
            stmt = stmt.where(InstitutionRoleAssignment.user_id == user_id)
        if campus_id is not None:
            stmt = stmt.where(InstitutionRoleAssignment.campus_id == campus_id)
        if department_id is not None:
            stmt = stmt.where(InstitutionRoleAssignment.department_id == department_id)
        return self.db.scalar(stmt) or 0

    def get_active_user_role_assignments(self, institution_id: UUID, user_id: UUID) -> list[InstitutionRoleAssignment]:
        stmt = select(InstitutionRoleAssignment).where(
            InstitutionRoleAssignment.institution_id == institution_id,
            InstitutionRoleAssignment.user_id == user_id,
            InstitutionRoleAssignment.status == STATUS_ACTIVE,
        )
        return list(self.db.scalars(stmt).all())

    def update_role_assignment(self, assignment: InstitutionRoleAssignment) -> InstitutionRoleAssignment:
        self.db.flush()
        self.db.refresh(assignment)
        return assignment
