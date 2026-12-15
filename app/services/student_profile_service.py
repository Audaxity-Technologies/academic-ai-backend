"""A student's profile, preferences and bookmarks.

Preferences change how things are explained and when reminders are offered. They never
change what a student may see: access stays with enrolment and the approval state of the
material. A preference is therefore never consulted in an authorization decision.
"""
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError

from app.core.constants import NoteStatus, UserRole
from app.models.academic_context import AcademicContext
from app.models.course import Course
from app.models.lecture import Lecture
from app.models.note import Note
from app.models.question_paper import QuestionPaper
from app.models.student_bookmark import (
    BOOKMARK_KINDS, LECTURE, NOTE, QUESTION_PAPER, TOPIC, StudentBookmark,
)
from app.models.student_profile import EXPLANATION_STYLES, StudentProfile
from app.models.syllabus import SyllabusTopic
from app.services.academic_context_service import course_context, describe_context
from app.services import student_links as links
from app.services.course_service import CourseService

PREFERENCE_FIELDS = (
    "explanation_style", "preferred_language", "daily_study_minutes",
    "study_reminders", "revision_reminders", "result_notifications",
    "material_notifications", "reduce_motion", "larger_text", "high_contrast",
)


def get_profile(db, user, *, create=True) -> StudentProfile | None:
    """This student's profile, created empty on first read so it is always coherent."""
    profile = db.get(StudentProfile, user.id)
    if profile is None and create:
        profile = StudentProfile(user_id=user.id)
        db.add(profile)
        try:
            db.commit()
        except IntegrityError:
            # A page asks for the profile more than once on a first visit, and the
            # other request created it first. Theirs is the same empty profile.
            db.rollback()
            return db.get(StudentProfile, user.id)
        db.refresh(profile)
    return profile


def enrolled_courses(db, user) -> list[Course]:
    if user.role == UserRole.TEACHER:
        query = select(Course).where(Course.teacher_id == user.id)
    else:
        query = select(Course).where(Course.students.any(id=user.id))
    return list(db.scalars(query.where(Course.is_active.is_(True))
                           .order_by(Course.name, Course.id)))


def describe_profile(db, user, profile: StudentProfile) -> dict:
    """The profile as the interface reads it, with the courses the student is in."""
    context = (db.get(AcademicContext, profile.academic_context_id)
               if profile.academic_context_id else None)
    courses = enrolled_courses(db, user)
    return {
        "user_id": user.id, "full_name": user.full_name, "email": user.email,
        "role": user.role, "created_at": user.created_at,
        "academic_context": describe_context(context),
        "courses": [
            {"id": course.id, "name": course.name, "code": course.code,
             "academic_context": describe_context(course_context(db, course))}
            for course in courses
        ],
        "preferences": {field: getattr(profile, field) for field in PREFERENCE_FIELDS},
        "updated_at": profile.updated_at,
    }


def update_preferences(db, user, body: dict) -> StudentProfile:
    profile = get_profile(db, user)
    style = body.get("explanation_style")
    if style is not None and style not in EXPLANATION_STYLES:
        raise HTTPException(422, "Choose an explanation style the tutor supports")
    for field, value in body.items():
        if field not in PREFERENCE_FIELDS:
            continue
        setattr(profile, field, value)
    db.commit()
    db.refresh(profile)
    return profile


def set_profile_context(db, user, context_id: UUID | None) -> StudentProfile:
    from app.services.academic_context_service import get_context

    profile = get_profile(db, user)
    if context_id is not None:
        get_context(db, user, context_id)
    profile.academic_context_id = context_id
    db.commit()
    db.refresh(profile)
    return profile


# --- Bookmarks ------------------------------------------------------------------------

def resolve_target(db, user, kind: str, target_id: UUID) -> dict:
    """Check that this student may open the thing being bookmarked, and name it.

    Permission is re-decided here from enrolment and approval state, which is why a
    bookmark cannot be used to reach a note that was later withdrawn.
    """
    if kind == NOTE:
        note = db.scalar(select(Note).where(Note.id == target_id))
        if note is None:
            raise HTTPException(404, "Note not found")
        lecture = db.get(Lecture, note.lecture_id)
        CourseService(db).get_course_for_user(lecture.course_id, user)
        if user.role == UserRole.STUDENT and note.status != NoteStatus.APPROVED:
            raise HTTPException(404, "Note not found")
        return {"course_id": lecture.course_id, "title": note.title,
                "subtitle": lecture.title, "link": links.note(note.id)}
    if kind == LECTURE:
        lecture = db.get(Lecture, target_id)
        if lecture is None:
            raise HTTPException(404, "Lecture not found")
        CourseService(db).get_course_for_user(lecture.course_id, user)
        return {"course_id": lecture.course_id, "title": lecture.title,
                "subtitle": None,
                "link": links.course_tab(lecture.course_id, "materials")}
    if kind == TOPIC:
        topic = db.get(SyllabusTopic, target_id)
        if topic is None:
            raise HTTPException(404, "Topic not found")
        CourseService(db).get_course_for_user(topic.course_id, user)
        return {"course_id": topic.course_id, "title": topic.title, "subtitle": None,
                "link": links.topic(topic.course_id, topic.id)}
    if kind == QUESTION_PAPER:
        paper = db.scalar(select(QuestionPaper).where(
            QuestionPaper.id == target_id, QuestionPaper.user_id == user.id))
        if paper is None:
            raise HTTPException(404, "Question paper not found")
        CourseService(db).get_course_for_user(paper.course_id, user)
        return {"course_id": paper.course_id, "title": paper.filename,
                "subtitle": str(paper.exam_year) if paper.exam_year else None,
                "link": links.course_tab(paper.course_id, "papers")}
    raise HTTPException(422, "Unknown bookmark kind")


def add_bookmark(db, user, kind: str, target_id: UUID, note: str | None) -> dict:
    if kind not in BOOKMARK_KINDS:
        raise HTTPException(422, "Unknown bookmark kind")
    target = resolve_target(db, user, kind, target_id)
    existing = db.scalar(select(StudentBookmark).where(
        StudentBookmark.user_id == user.id, StudentBookmark.kind == kind,
        StudentBookmark.target_id == target_id))
    if existing is None:
        existing = StudentBookmark(user_id=user.id, kind=kind, target_id=target_id,
                                   course_id=target["course_id"])
        db.add(existing)
    existing.note = note
    db.commit()
    db.refresh(existing)
    return {**target, "id": existing.id, "kind": kind, "target_id": target_id,
            "note": existing.note, "created_at": existing.created_at}


def remove_bookmark(db, user, bookmark_id: UUID) -> None:
    removed = db.execute(delete(StudentBookmark).where(
        StudentBookmark.id == bookmark_id, StudentBookmark.user_id == user.id))
    if removed.rowcount == 0:
        raise HTTPException(404, "Bookmark not found")
    db.commit()


def list_bookmarks(db, user, *, kind=None, course_id=None, limit=100,
                   offset=0) -> dict:
    """This student's bookmarks, with any whose target they can no longer open omitted."""
    query = select(StudentBookmark).where(StudentBookmark.user_id == user.id)
    if kind is not None:
        query = query.where(StudentBookmark.kind == kind)
    if course_id is not None:
        CourseService(db).get_course_for_user(course_id, user)
        query = query.where(StudentBookmark.course_id == course_id)
    total = db.scalar(query.with_only_columns(func.count()).order_by(None))
    rows = list(db.scalars(query.order_by(StudentBookmark.created_at.desc(),
                                          StudentBookmark.id)
                           .offset(offset).limit(limit)))
    items = []
    for row in rows:
        try:
            target = resolve_target(db, user, row.kind, row.target_id)
        except HTTPException:
            # The material is gone or no longer published. The bookmark is kept, but it
            # is not listed, because listing it would name something out of reach.
            continue
        items.append({**target, "id": row.id, "kind": row.kind,
                      "target_id": row.target_id, "note": row.note,
                      "created_at": row.created_at})
    return {"items": items, "total": total or 0, "unavailable": len(rows) - len(items)}


def bookmarked_targets(db, user, kind: str, target_ids) -> set[UUID]:
    """Which of these are already bookmarked, so a list can show its own state."""
    ids = list(target_ids)
    if not ids:
        return set()
    return set(db.scalars(select(StudentBookmark.target_id).where(
        StudentBookmark.user_id == user.id, StudentBookmark.kind == kind,
        StudentBookmark.target_id.in_(ids))))
