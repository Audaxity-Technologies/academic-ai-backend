"""Reading and writing the academic situation a course or a student sits in.

One shape serves schools, coaching institutes and colleges, with every academic field
optional. The rules are deliberately narrow: a teacher may describe the context of a
course they own, a student may describe their own, and nobody may read a context that
neither their courses nor their profile points at.
"""
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select

from app.core.constants import UserRole
from app.models.academic_context import (
    SEGMENT_LABELS, SEGMENTS, AcademicContext,
)
from app.models.course import Course
from app.models.student_profile import StudentProfile
from app.services.course_service import CourseService


def describe_context(context: AcademicContext | None) -> dict | None:
    """A context as the interface reads it, including what to call each field.

    The labels travel with the data so a screen can say "Grade" to a school student and
    "Semester" to a college student without the segment being hardcoded in the frontend.
    """
    if context is None:
        return None
    return {
        "id": context.id, "segment": context.segment,
        "institution_name": context.institution_name,
        "academic_level": context.academic_level,
        "learning_group": context.learning_group,
        "academic_period": context.academic_period,
        "target_examination": context.target_examination,
        "subject_area": context.subject_area,
        "academic_year": context.academic_year,
        "starts_on": context.starts_on, "ends_on": context.ends_on,
        "details": context.details or {},
        "labels": context.labels(),
        "summary": context.describe(),
    }


def segment_labels() -> dict[str, dict[str, str]]:
    return SEGMENT_LABELS


def readable_context_ids(db, user) -> set[UUID]:
    """Contexts this user may read: their own profile's, and their courses'."""
    found = set(db.scalars(select(StudentProfile.academic_context_id).where(
        StudentProfile.user_id == user.id,
        StudentProfile.academic_context_id.is_not(None),
    )))
    if user.role == UserRole.TEACHER:
        courses = select(Course.academic_context_id).where(
            Course.teacher_id == user.id, Course.academic_context_id.is_not(None))
    else:
        courses = (select(Course.academic_context_id)
                   .where(Course.academic_context_id.is_not(None),
                          Course.students.any(id=user.id)))
    found.update(db.scalars(courses))
    found.update(db.scalars(select(AcademicContext.id).where(
        AcademicContext.owner_id == user.id)))
    return found


def get_context(db, user, context_id: UUID) -> AcademicContext:
    context = db.get(AcademicContext, context_id)
    if context is None or context_id not in readable_context_ids(db, user):
        raise HTTPException(404, "Academic context not found")
    return context


def create_context(db, user, body: dict) -> AcademicContext:
    if body.get("segment") not in SEGMENTS:
        raise HTTPException(422, "Choose a known education segment")
    context = AcademicContext(owner_id=user.id, **body)
    db.add(context)
    db.commit()
    db.refresh(context)
    return context


def update_context(db, user, context_id: UUID, body: dict) -> AcademicContext:
    context = get_context(db, user, context_id)
    if context.owner_id != user.id:
        raise HTTPException(403, "Only whoever created this context can change it")
    if "segment" in body and body["segment"] not in SEGMENTS:
        raise HTTPException(422, "Choose a known education segment")
    for key, value in body.items():
        setattr(context, key, value)
    db.commit()
    db.refresh(context)
    return context


def list_contexts(db, user) -> list[AcademicContext]:
    ids = readable_context_ids(db, user)
    if not ids:
        return []
    return list(db.scalars(select(AcademicContext)
                           .where(AcademicContext.id.in_(ids))
                           .order_by(AcademicContext.created_at.desc())))


def attach_to_course(db, user, course_id: UUID, context_id: UUID | None) -> Course:
    """Point a course at a context. Only the teacher who owns the course may do it."""
    course = CourseService(db).get_course(course_id, user)
    if context_id is not None:
        get_context(db, user, context_id)
    course.academic_context_id = context_id
    db.commit()
    db.refresh(course)
    return course


def course_context(db, course: Course) -> AcademicContext | None:
    if course.academic_context_id is None:
        return None
    return db.get(AcademicContext, course.academic_context_id)
