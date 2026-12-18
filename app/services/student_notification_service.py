"""Notifications a student actually owns.

This replaces a placeholder router that answered every caller with an empty list, took no
authentication and stored nothing.

Three rules:

* A notification belongs to one student and is only ever read by that student. Every
  query here is built from the authenticated user's id.
* Delivery is idempotent. Each row carries the key of the event it came from and a unique
  constraint on `(user, kind, event_key)`, so running delivery again inserts nothing and
  a student is never told the same thing twice.
* A notification states something that already happened and links to it rather than
  copying it. Opening the link re-checks permission, so a notification about material
  later withdrawn leads nowhere instead of leaking it.

Each kind is matched to a preference, and a student who turned a kind off is not given
rows of it to ignore.
"""
import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert

from app.core.constants import NoteStatus
from app.models.course import Course, course_students
from app.models.lecture import Lecture
from app.models.note import Note
from app.models.student_notification import (
    EXAM_APPROACHING, KIND_PREFERENCES, LECTURE_ADDED, NOTE_APPROVED,
    NOTIFICATION_KINDS, REVISION_DUE, StudentNotification,
)
from app.models.study_plan import StudyGoal
from app.models.syllabus import SyllabusTopic
from app.models.topic_mastery import TopicMastery
from app.services import student_links as links
from app.services.student_profile_service import get_profile

logger = logging.getLogger(__name__)

# How far ahead an examination is worth mentioning.
EXAM_HORIZON_DAYS = 14
# How many rows one delivery pass may add per student, so a quiet month of material does
# not arrive as a wall of notices.
MAX_PER_PASS = 20


def allowed_kinds(profile) -> set[str]:
    """The kinds this student has asked to hear about."""
    return {kind for kind in NOTIFICATION_KINDS
            if getattr(profile, KIND_PREFERENCES.get(kind, ""), True)}


def deliver(db, user_id: UUID, rows: list[dict]) -> int:
    """Insert notifications, skipping any whose event already reached this student."""
    if not rows:
        return 0
    statement = insert(StudentNotification).values(
        [{**row, "user_id": user_id} for row in rows[:MAX_PER_PASS]])
    # `RETURNING` names exactly the rows that were inserted, which with
    # `ON CONFLICT DO NOTHING` excludes the ones already delivered. Counting them is
    # exact, where `rowcount` on a multi-row upsert is driver-dependent and can be -1.
    inserted = db.execute(statement.on_conflict_do_nothing(
        constraint="uq_student_notifications_event",
    ).returning(StudentNotification.id)).all()
    return len(inserted)


def student_course_ids(db, user_id: UUID) -> list[UUID]:
    return list(db.scalars(select(course_students.c.course_id)
                           .where(course_students.c.student_id == user_id)))


def collect(db, user, profile) -> list[dict]:
    """Build the notifications this student's own data justifies right now.

    Every row states a fact already recorded elsewhere: a note that is approved, a
    revision that is due, an examination whose date has arrived within the horizon.
    Nothing here predicts or invents.
    """
    kinds = allowed_kinds(profile)
    course_ids = student_course_ids(db, user.id)
    rows: list[dict] = []
    if not course_ids:
        return rows
    now = datetime.now(UTC)

    if NOTE_APPROVED in kinds:
        recent = db.execute(
            select(Note.id, Note.title, Lecture.id, Lecture.title, Course.id, Course.name)
            .join(Lecture, Lecture.id == Note.lecture_id)
            .join(Course, Course.id == Lecture.course_id)
            .where(Lecture.course_id.in_(course_ids),
                   Note.status == NoteStatus.APPROVED)
            .order_by(Note.updated_at.desc()).limit(10)
        ).all()
        for note_id, note_title, lecture_id, lecture_title, course_id, course_name in recent:
            rows.append({
                "kind": NOTE_APPROVED, "event_key": f"note:{note_id}",
                "course_id": course_id,
                "title": f"Notes published: {note_title or lecture_title}",
                "body": f"{course_name} — the notes for this lecture are now available.",
                "link": links.note(note_id),
                "details": {"lecture_id": str(lecture_id)},
            })

    if LECTURE_ADDED in kinds:
        # Only lectures a student can open: those whose notes are approved, which is
        # what the student lecture list shows. Announcing every recorded lecture told
        # students about drafts they could not see (and showed a draft's working
        # title), with a link to a course page that did not list it. A lecture whose
        # notes were just announced above is not announced a second time.
        announced = {row["details"]["lecture_id"] for row in rows
                     if row["kind"] == NOTE_APPROVED}
        lectures = db.execute(
            select(Lecture.id, Lecture.title, Note.id, Course.id, Course.name)
            .join(Note, Note.lecture_id == Lecture.id)
            .join(Course, Course.id == Lecture.course_id)
            .where(Lecture.course_id.in_(course_ids),
                   Note.status == NoteStatus.APPROVED)
            .order_by(Lecture.created_at.desc()).limit(5)
        ).all()
        for lecture_id, lecture_title, note_id, course_id, course_name in lectures:
            if str(lecture_id) in announced:
                continue
            rows.append({
                "kind": LECTURE_ADDED, "event_key": f"lecture:{lecture_id}",
                "course_id": course_id, "title": f"New lecture: {lecture_title}",
                "body": course_name,
                "link": links.note(note_id),
                "details": None,
            })

    if REVISION_DUE in kinds:
        due = db.execute(select(TopicMastery, SyllabusTopic.title).join(
            SyllabusTopic, SyllabusTopic.id == TopicMastery.topic_id).where(
            TopicMastery.user_id == user.id,
            TopicMastery.course_id.in_(course_ids),
            TopicMastery.next_review_at.is_not(None),
            TopicMastery.next_review_at <= now,
        ).order_by(TopicMastery.next_review_at).limit(5)).all()
        for row, topic_title in due:
            day = row.next_review_at.date().isoformat()
            rows.append({
                "kind": REVISION_DUE,
                "event_key": f"review:{row.topic_id}:{day}",
                "course_id": row.course_id,
                "title": f"Time to review: {topic_title}",
                "body": "Your estimated retention has fallen since you last showed this.",
                "link": links.topic(row.course_id, row.topic_id),
                "details": {"topic_id": str(row.topic_id)},
            })

    if EXAM_APPROACHING in kinds:
        horizon = (now + timedelta(days=EXAM_HORIZON_DAYS)).date()
        goals = db.scalars(select(StudyGoal).where(
            StudyGoal.user_id == user.id, StudyGoal.course_id.in_(course_ids),
            StudyGoal.deadline >= now.date(), StudyGoal.deadline <= horizon,
        ).order_by(StudyGoal.deadline).limit(5)).all()
        for goal in goals:
            remaining = (goal.deadline - now.date()).days
            rows.append({
                "kind": EXAM_APPROACHING, "event_key": f"goal:{goal.id}",
                "course_id": goal.course_id, "title": f"{goal.title} is approaching",
                "body": ("Today." if remaining == 0 else
                         f"In {remaining} day{'' if remaining == 1 else 's'}."),
                "link": links.planner(goal.course_id),
                "details": {"goal_id": str(goal.id),
                            "deadline": goal.deadline.isoformat()},
            })
    return rows


def refresh(db, user) -> int:
    """Bring this student's notifications up to date. Safe to call on every read."""
    profile = get_profile(db, user)
    try:
        added = deliver(db, user.id, collect(db, user, profile))
        db.commit()
        return added
    except Exception:
        db.rollback()
        logger.warning("Notification refresh failed for user %s", user.id,
                       exc_info=True)
        return 0


def list_notifications(db, user, *, unread_only=False, limit=50, offset=0) -> dict:
    refresh(db, user)
    query = select(StudentNotification).where(StudentNotification.user_id == user.id)
    if unread_only:
        query = query.where(StudentNotification.read_at.is_(None))
    total = db.scalar(query.with_only_columns(func.count()).order_by(None)) or 0
    unread = db.scalar(select(func.count()).select_from(StudentNotification).where(
        StudentNotification.user_id == user.id,
        StudentNotification.read_at.is_(None))) or 0
    items = list(db.scalars(query.order_by(StudentNotification.created_at.desc(),
                                           StudentNotification.id)
                            .offset(offset).limit(limit)))
    return {"items": items, "total": total, "unread": unread}


def mark_read(db, user, notification_id: UUID) -> StudentNotification:
    notification = db.scalar(select(StudentNotification).where(
        StudentNotification.id == notification_id,
        StudentNotification.user_id == user.id))
    if notification is None:
        # Not "forbidden": a notification belonging to someone else does not exist as
        # far as this student is concerned.
        raise HTTPException(404, "Notification not found")
    if notification.read_at is None:
        notification.read_at = datetime.now(UTC)
        db.commit()
        db.refresh(notification)
    return notification


def mark_all_read(db, user) -> int:
    changed = db.execute(update(StudentNotification).where(
        StudentNotification.user_id == user.id,
        StudentNotification.read_at.is_(None),
    ).values(read_at=datetime.now(UTC)).returning(StudentNotification.id)).all()
    db.commit()
    return len(changed)
