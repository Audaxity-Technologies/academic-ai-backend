"""Student-facing progress, revision priorities, and syllabus version continuity."""
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.database.dependencies.auth import get_current_user
from app.database.dependencies.database import get_db
from app.models.user import User
from app.schemas.student_progress import (
    ContinuityResponse, RevisionPlanResponse, StudentProgressResponse,
)
from app.services.course_service import CourseService
from app.services.student_progress_service import revision_plan, student_progress
from app.services.syllabus_continuity_service import student_continuity_report
from app.services.syllabus_coverage_service import checked_version

router = APIRouter(prefix="/courses", tags=["Student progress"])


@router.get("/{course_id}/student-progress", response_model=StudentProgressResponse)
def progress(course_id: UUID, version_id: UUID | None = None, legacy: bool = False,
             db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Teaching coverage and this student's mastery, reported as separate metrics."""
    CourseService(db).get_course_for_user(course_id, user)
    version = checked_version(db, course_id, version_id, legacy)
    return student_progress(db, user, course_id, version)


@router.get("/{course_id}/revision-plan", response_model=RevisionPlanResponse)
def revision(course_id: UUID, version_id: UUID | None = None, legacy: bool = False,
             limit: int = Query(20, ge=1, le=100),
             db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Rank what to revise next from the student's own activity and the teaching record."""
    CourseService(db).get_course_for_user(course_id, user)
    version = checked_version(db, course_id, version_id, legacy)
    return revision_plan(db, user, course_id, version, limit)


@router.get("/{course_id}/syllabus/continuity", response_model=ContinuityResponse)
def continuity(course_id: UUID, version_id: UUID | None = None, legacy: bool = False,
               db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Show which of the student's saved work belongs to a superseded syllabus version."""
    CourseService(db).get_course_for_user(course_id, user)
    version = checked_version(db, course_id, version_id, legacy)
    return student_continuity_report(db, user.id, course_id, version)
