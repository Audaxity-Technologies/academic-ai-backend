"""Institution-to-course linkage and the institution's academic view.

Every route here resolves the tenant context first, so an institution identifier in a
path or header is never trusted on its own: the caller must hold an active membership,
and what they see is narrowed to their scope.
"""
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.database.dependencies.database import get_db
from app.database.dependencies.institution import (
    TenantContext, require_institution_permission,
)
from app.services.institution_academic_service import (
    academic_overview, attach_course, detach_course, institution_courses,
    institution_people,
)

# The parent institutions router already supplies the /institutions prefix.
router = APIRouter(tags=["Institution academics"])


class CourseLink(BaseModel):
    """Which group a course is delivered to. `null` keeps it in the institution only."""

    academic_group_id: UUID | None = None


@router.get("/{institution_id}/academics/overview")
def overview(institution_id: UUID,
             context: TenantContext = Depends(
                 require_institution_permission("institution.read")),
             db: Session = Depends(get_db)):
    """Structure, teaching activity and cohort mastery, as three separate readings.

    Teaching coverage is never used to infer mastery, and a cohort below the minimum is
    withheld rather than averaged.
    """
    return academic_overview(db, context)


@router.get("/{institution_id}/academics/courses")
def courses(institution_id: UUID, group_id: UUID | None = None,
            limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
            context: TenantContext = Depends(
                require_institution_permission("institution.read")),
            db: Session = Depends(get_db)):
    """Courses of this institution the caller's scope admits."""
    return institution_courses(db, context, group_id=group_id, limit=limit,
                               offset=offset)


@router.get("/{institution_id}/academics/people")
def people(institution_id: UUID,
           context: TenantContext = Depends(
               require_institution_permission("institution.members.read")),
           db: Session = Depends(get_db)):
    """Membership counts by role. No individual's private activity is included."""
    return institution_people(db, context)


@router.put("/{institution_id}/academics/courses/{course_id}")
def link_course(institution_id: UUID, course_id: UUID, body: CourseLink,
                context: TenantContext = Depends(
                    require_institution_permission("group.update")),
                db: Session = Depends(get_db)):
    """Place an existing course inside this institution's hierarchy.

    Nothing academic moves: the course keeps its teacher, students, lectures, syllabus
    and every student's mastery. Only its place in the structure changes.
    """
    course = attach_course(db, context, course_id, body.academic_group_id)
    return {"course_id": course.id, "institution_id": course.institution_id,
            "academic_group_id": course.academic_group_id}


@router.delete("/{institution_id}/academics/courses/{course_id}")
def unlink_course(institution_id: UUID, course_id: UUID,
                  context: TenantContext = Depends(
                      require_institution_permission("group.update")),
                  db: Session = Depends(get_db)):
    """Detach a course. No academic record is touched."""
    course = detach_course(db, context, course_id)
    return {"course_id": course.id, "institution_id": None,
            "academic_group_id": None}
