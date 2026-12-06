"""Notes across every course a student is in, searchable and filterable.

Until now a student reached notes one lecture at a time inside a single course screen.
This reads them as one library while keeping the rules the note routes already enforce:
a student sees a note only if they are enrolled in its course and the teacher approved
it. Both conditions are applied in SQL, so there is no route and no filter combination
that returns a draft to a student.

Search is deliberately simple and honest: it matches the note title, the lecture title
and the note's own text, using PostgreSQL `ILIKE` over the stored JSONB rendered as text.
It is not a semantic search — that is what the AI tutor's retrieval is for — and it is
not presented as one.
"""
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import String, cast, func, or_, select

from app.core.constants import NoteStatus, UserRole
from app.models.course import Course
from app.models.lecture import Lecture
from app.models.note import Note
from app.models.syllabus import SyllabusTopic
from app.models.syllabus_mapping import SyllabusMapping
from app.services.course_service import CourseService
from app.services.student_profile_service import (
    bookmarked_targets, enrolled_courses,
)

MAX_PAGE = 50
COVERED_STATUSES = ("covered", "partial", "partially_covered")


def visible_notes(db, user, course_ids=None):
    """The notes query for this user, with approval and enrolment already applied.

    Approved notes only, for everyone. These are the student pages; a teacher
    reaches them as "Student view" and must see what a student sees. Drafts are
    reviewed on the teacher's own course page, which reads the course routes.
    """
    query = (select(Note, Lecture, Course)
             .join(Lecture, Lecture.id == Note.lecture_id)
             .join(Course, Course.id == Lecture.course_id)
             .where(Note.status == NoteStatus.APPROVED))
    if user.role == UserRole.TEACHER:
        query = query.where(Course.teacher_id == user.id)
    else:
        # Enrolment and approval, both in SQL. Neither is a frontend concern.
        query = query.where(Course.students.any(id=user.id))
    if course_ids:
        query = query.where(Course.id.in_(list(course_ids)))
    return query


def note_library(db, user, *, course_id=None, lecture_id=None, topic_id=None,
                 search=None, since=None, until=None, bookmarked=False,
                 limit=20, offset=0) -> dict:
    """One page of the student's note library, with the filters that were applied."""
    limit = max(1, min(limit, MAX_PAGE))
    if course_id is not None:
        CourseService(db).get_course_for_user(course_id, user)
    query = visible_notes(db, user, [course_id] if course_id else None)
    if lecture_id is not None:
        query = query.where(Lecture.id == lecture_id)
    if topic_id is not None:
        topic = db.get(SyllabusTopic, topic_id)
        if topic is None:
            raise HTTPException(404, "Topic not found")
        CourseService(db).get_course_for_user(topic.course_id, user)
        # Lectures the alignment engine found this topic in. Coverage evidence decides
        # which lectures are relevant; it says nothing about the student's understanding.
        query = query.where(Lecture.id.in_(
            select(SyllabusMapping.lecture_id).where(
                SyllabusMapping.syllabus_topic_id == topic_id,
                SyllabusMapping.status.in_(COVERED_STATUSES))))
    if search:
        pattern = f"%{search.strip()}%"
        query = query.where(or_(
            Note.title.ilike(pattern), Lecture.title.ilike(pattern),
            cast(Note.content, String).ilike(pattern)))
    if since is not None:
        query = query.where(Note.updated_at >= since)
    if until is not None:
        query = query.where(Note.updated_at <= until)
    if bookmarked:
        from app.models.student_bookmark import NOTE, StudentBookmark
        query = query.where(Note.id.in_(select(StudentBookmark.target_id).where(
            StudentBookmark.user_id == user.id, StudentBookmark.kind == NOTE)))

    total = db.scalar(query.with_only_columns(func.count()).order_by(None)) or 0
    rows = db.execute(query.order_by(Note.updated_at.desc(), Note.id)
                      .offset(offset).limit(limit)).all()
    from app.models.student_bookmark import NOTE

    marked = bookmarked_targets(db, user, NOTE, [note.id for note, _, _ in rows])
    items = [
        {
            "note_id": note.id, "title": note.title, "status": note.status,
            "updated_at": note.updated_at, "created_at": note.created_at,
            "lecture_id": lecture.id, "lecture_title": lecture.title,
            "course_id": course.id, "course_name": course.name,
            "course_code": course.code,
            "summary": summarize(note.content),
            "has_pdf": note.pdf_path is not None,
            "bookmarked": note.id in marked,
        }
        for note, lecture, course in rows
    ]
    return {
        "items": items, "total": total, "limit": limit, "offset": offset,
        "filters": {"course_id": course_id, "lecture_id": lecture_id,
                    "topic_id": topic_id, "search": search or None,
                    "bookmarked": bookmarked},
    }


def summarize(content) -> str | None:
    """The note's own summary line, if it wrote one. Never invented."""
    if not isinstance(content, dict):
        return None
    summary = content.get("summary")
    return summary.strip()[:400] if isinstance(summary, str) and summary.strip() else None


def library_facets(db, user) -> dict:
    """What the student can filter by, counted from what they may actually see."""
    query = visible_notes(db, user)
    per_course = db.execute(
        query.with_only_columns(Course.id, Course.name, Course.code, func.count(Note.id))
        .order_by(None).group_by(Course.id, Course.name, Course.code)
    ).all()
    return {
        "courses": [{"course_id": course_id, "name": name, "code": code, "notes": count}
                    for course_id, name, code, count in per_course],
        "total_notes": sum(count for *_, count in per_course),
    }


def course_lectures(db, user, course_id: UUID) -> list[dict]:
    """Lectures of one course with whether a student can read their notes yet.

    Answered as a student sees it for every caller, like the rest of the student
    pages (see `visible_notes`).
    """
    CourseService(db).get_course_for_user(course_id, user)
    rows = db.execute(
        select(Lecture, Note)
        .outerjoin(Note, Note.lecture_id == Lecture.id)
        .where(Lecture.course_id == course_id)
        .order_by(Lecture.created_at.desc(), Lecture.id)
    ).all()
    lectures = []
    for lecture, note in rows:
        readable = note is not None and note.status == NoteStatus.APPROVED
        lectures.append({
            "lecture_id": lecture.id, "title": lecture.title,
            "created_at": lecture.created_at, "status": lecture.status,
            "source_type": lecture.source_type, "language": lecture.language,
            "alignment_status": lecture.alignment_status,
            "has_transcript": lecture.transcript_path is not None,
            "note_id": note.id if readable else None,
            "note_status": note.status if readable else None,
            "notes_available": readable,
        })
    return lectures
