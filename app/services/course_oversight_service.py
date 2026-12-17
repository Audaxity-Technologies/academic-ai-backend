"""What was taught in one course, for the person accountable for it.

The delivery dashboard counts lectures. It could not answer the next question anyone
asks of a count, which is "what were they?". This does, under the same scope as every
other institutional read: a course outside the viewer's scope is not found.

Two limits are deliberate:

* **Only published notes can be opened.** A draft is the teacher's unfinished work, made
  by a model and not yet checked by them. That a lecture has an unpublished draft is
  shown; its words are not.
* **Nothing about students.** No names, no answers, no questions put to the tutor.
"""
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.constants import NoteStatus
from app.models.lecture import Lecture
from app.models.note import Note
from app.models.syllabus import SyllabusTopic
from app.models.syllabus_mapping import SyllabusMapping
from app.models.user import User
from app.services.delivery_repository import _scoped_courses
from app.services.syllabus_alignment_service import active_version


def _visible_course(db: Session, context, course_id: UUID):
    course = next((item for item in _scoped_courses(db, context)
                   if item.id == course_id), None)
    if course is None:
        # The same answer as for a course that does not exist.
        raise HTTPException(404, "Course not found in this institution")
    return course


def course_teaching(db: Session, context, course_id: UUID) -> dict:
    """The course's lectures, newest first, with the syllabus topics each covered."""
    course = _visible_course(db, context, course_id)
    teacher = db.get(User, course.teacher_id) if course.teacher_id else None
    rows = db.execute(
        select(Lecture, Note).outerjoin(Note, Note.lecture_id == Lecture.id)
        .where(Lecture.course_id == course.id)
        .order_by(Lecture.created_at.desc(), Note.created_at.desc())
    ).all()

    topics: dict[UUID, list[str]] = {}
    version = active_version(db, course.id)
    if version is not None:
        for lecture_id, title in db.execute(
            select(SyllabusMapping.lecture_id, SyllabusTopic.title)
            .join(SyllabusTopic, SyllabusTopic.id == SyllabusMapping.syllabus_topic_id)
            .where(SyllabusTopic.syllabus_document_id == version,
                   SyllabusMapping.lecture_id.in_([row.id for row, _ in rows]),
                   # "Mentioned" and "not covered" are not what a lecture taught.
                   SyllabusMapping.status.in_(("covered", "partially_covered", "partial")))
            .order_by(SyllabusTopic.position)
        ):
            topics.setdefault(lecture_id, []).append(title)

    lectures, seen = [], set()
    for lecture, note in rows:
        if lecture.id in seen:
            continue
        seen.add(lecture.id)
        published = note is not None and note.status == NoteStatus.APPROVED
        content = note.content if published and isinstance(note.content, dict) else {}
        lectures.append({
            "lecture_id": lecture.id,
            "title": (note.title if published else None) or lecture.title,
            "taught_on": lecture.created_at.date(),
            "status": ("published" if published else
                       "waiting" if note is not None else lecture.status.value),
            "summary": content.get("summary") or None,
            "topics": topics.get(lecture.id, []),
        })
    return {
        "course": {"id": course.id, "code": course.code, "name": course.name,
                   "teacher": (teacher.full_name or teacher.email) if teacher else None},
        "has_syllabus": version is not None,
        "lectures": lectures,
    }


def published_notes(db: Session, context, course_id: UUID, lecture_id: UUID) -> dict:
    """One lecture's published notes, exactly as students read them."""
    course = _visible_course(db, context, course_id)
    note = db.scalar(
        select(Note).join(Lecture, Lecture.id == Note.lecture_id)
        .where(Lecture.id == lecture_id, Lecture.course_id == course.id,
               Note.status == NoteStatus.APPROVED)
        .order_by(Note.created_at.desc()))
    if note is None:
        raise HTTPException(404, "These notes have not been published")
    return {"title": note.title, "content": note.content}
