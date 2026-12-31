"""Product analytics and onboarding, from what people really did.

Two sources, used for what each is good at:

* The product's own records (courses, syllabi, lectures, enrolments, tutor
  messages) say what people have *achieved*. Onboarding checklists and funnels
  are computed from them, so they cannot drift from the truth, need no
  instrumentation in every service, and cover people who used Minutes before
  analytics existed.
* `product_events` says how people *use* the screens: which pages are visited,
  how many people come back, where errors are shown. The browser sends these.

Nothing here stores content, free text, email addresses or ids in paths.
"""
from __future__ import annotations

import hashlib
import hmac
import re
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import delete, distinct, exists, func, select
from sqlalchemy.orm import Session

from app.core import shared_state
from app.core.config import settings
from app.core.constants import LectureStatus, NoteStatus, UserRole
from app.models.conversation import ConversationMessage, ConversationThread
from app.models.course import Course, course_students
from app.models.course_invitation import CourseInvitation
from app.models.institution import (
    MEMBERSHIP_ACTIVE,
    Institution,
    InstitutionMembership,
)
from app.models.institution_invitation import InstitutionInvitation
from app.models.lecture import Lecture
from app.models.note import Note
from app.models.practice_exam import PracticeExam
from app.models.product_event import ProductEvent
from app.models.syllabus_document import SyllabusDocument
from app.models.user import User

# ---------------------------------------------------------------- events

# The only names the browser may send, and the only properties each may carry,
# with the values allowed. Anything else is dropped, not stored.
EVENTS: dict[str, dict[str, set[str] | None]] = {
    "page_view": {},
    "onboarding_step_opened": {"step": None},
    "onboarding_dismissed": {},
    "feature_used": {"feature": None},
    "error_shown": {"kind": {"network", "server", "render", "unhandled", "offline"}},
}
_TOKEN = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
_ID_SEGMENT = re.compile(
    r"^([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|\d+|[A-Za-z0-9_-]{20,})$",
    re.IGNORECASE)
MAX_PER_BATCH = 25
EVENTS_PER_WINDOW = 300
WINDOW_SECONDS = 15 * 60


def actor_for(user_id: UUID) -> str:
    """A stable stand-in for a person that cannot be reversed without the secret."""
    key = (settings.JWT_SECRET_KEY or "").encode()
    return hmac.new(key, b"analytics:" + str(user_id).encode(), hashlib.sha256).hexdigest()[:32]


def route_pattern(path: str | None) -> str | None:
    """`/courses/3f2a…/lectures/9b1c…?tab=x` becomes `/courses/:id/lectures/:id`."""
    if not path or not path.startswith("/"):
        return None
    path = path.split("?", 1)[0].split("#", 1)[0]
    parts = [":id" if _ID_SEGMENT.match(part) else part.lower()
             for part in path.split("/") if part]
    cleaned = "/" + "/".join(part for part in parts if re.fullmatch(r"[:a-z0-9_-]{1,40}", part))
    return cleaned[:120]


def clean_properties(name: str, properties: dict | None) -> dict:
    allowed = EVENTS[name]
    out: dict[str, str] = {}
    for key, value in (properties or {}).items():
        if key not in allowed or not isinstance(value, str):
            continue
        values = allowed[key]
        if (values is None and _TOKEN.match(value)) or (values is not None and value in values):
            out[key] = value
    return out


def _institution_of(db: Session, user: User) -> UUID | None:
    return db.scalar(select(InstitutionMembership.institution_id).where(
        InstitutionMembership.user_id == user.id,
        InstitutionMembership.status == MEMBERSHIP_ACTIVE).limit(1))


def record_events(db: Session, user: User, events: list[dict]) -> int:
    """Store what passes the rules; return how many were kept."""
    if not settings.ANALYTICS_ENABLED:
        return 0
    actor = actor_for(user.id)
    budget_key = "analytics:" + actor
    windows = shared_state.windows
    institution_id = _institution_of(db, user)
    role = user.role.value if hasattr(user.role, "value") else str(user.role)
    kept = 0
    for event in events[:MAX_PER_BATCH]:
        name = event.get("name")
        if name not in EVENTS:
            continue
        if windows.count(budget_key, WINDOW_SECONDS) >= EVENTS_PER_WINDOW:
            break
        windows.add(budget_key, WINDOW_SECONDS)
        db.add(ProductEvent(name=name, actor=actor, role=role,
                            institution_id=institution_id,
                            path=route_pattern(event.get("path")),
                            properties=clean_properties(name, event.get("properties"))))
        kept += 1
    if kept:
        db.commit()
    return kept


def purge_old_events(db: Session) -> int:
    cutoff = datetime.now(UTC) - timedelta(days=settings.ANALYTICS_RETENTION_DAYS)
    result = db.execute(delete(ProductEvent).where(ProductEvent.created_at < cutoff))
    db.commit()
    return result.rowcount or 0


# ------------------------------------------------------------ onboarding

def _step(key: str, title: str, done: bool, href: str, detail: str) -> dict:
    return {"key": key, "title": title, "done": bool(done), "href": href, "detail": detail}


def _any(db: Session, statement) -> bool:
    return bool(db.scalar(select(exists(statement))))


def teacher_steps(db: Session, user: User) -> list[dict]:
    courses = select(Course.id).where(Course.teacher_id == user.id)
    return [
        _step("create_course", "Create your first course",
              _any(db, courses), "/teach/courses",
              "A course holds its syllabus, lectures and students."),
        _step("confirm_syllabus", "Add and confirm the syllabus",
              _any(db, select(SyllabusDocument.id).where(
                  SyllabusDocument.course_id.in_(courses),
                  SyllabusDocument.confirmed_at.is_not(None))),
              "/teach/courses",
              "Minutes uses it to plan classes and track what has been covered."),
        _step("first_lecture", "Record or upload a lecture",
              _any(db, select(Lecture.id).where(Lecture.course_id.in_(courses))),
              "/teach/courses",
              "Notes are written from the recording and mapped to the syllabus."),
        _step("approve_notes", "Review and publish the notes",
              _any(db, select(Note.id).join(Lecture, Lecture.id == Note.lecture_id).where(
                  Lecture.course_id.in_(courses), Note.status == NoteStatus.APPROVED)),
              "/teach/courses",
              "Students see notes only after you approve them."),
        _step("invite_students", "Invite your students",
              _any(db, select(CourseInvitation.id).where(CourseInvitation.course_id.in_(courses)))
              or _any(db, select(course_students.c.student_id).where(
                  course_students.c.course_id.in_(courses))),
              "/teach/courses",
              "Share the course so students can read notes and ask the tutor."),
    ]


def student_steps(db: Session, user: User) -> list[dict]:
    threads = select(ConversationThread.id).where(ConversationThread.user_id == user.id)
    return [
        _step("join_course", "Join a course",
              _any(db, select(course_students.c.course_id).where(
                  course_students.c.student_id == user.id)),
              "/workspace/courses", "Use the invitation your teacher sent."),
        _step("ask_tutor", "Ask the tutor a question",
              _any(db, select(ConversationMessage.id).where(
                  ConversationMessage.thread_id.in_(threads),
                  ConversationMessage.role == "user")),
              "/workspace/courses", "Answers come from your course's own notes."),
        _step("practice", "Take a practice test",
              _any(db, select(PracticeExam.id).where(PracticeExam.user_id == user.id)),
              "/workspace/progress", "See which topics need another look."),
    ]


def administrator_steps(db: Session, user: User) -> list[dict]:
    led = select(InstitutionMembership.institution_id).where(
        InstitutionMembership.user_id == user.id,
        InstitutionMembership.status == MEMBERSHIP_ACTIVE,
        InstitutionMembership.role.in_(("owner", "administrator")))
    return [
        _step("institution", "Set up your institution",
              _any(db, select(Institution.id).where(Institution.id.in_(led))),
              "/institution", "Name it and add its departments and programmes."),
        _step("invite_staff", "Invite teachers and staff",
              _any(db, select(InstitutionInvitation.id).where(
                  InstitutionInvitation.institution_id.in_(led))),
              "/institution/people", "They join with the role you choose."),
        _step("courses", "Bring courses into the institution",
              _any(db, select(Course.id).where(Course.institution_id.in_(led))),
              "/institution", "See coverage and progress across them."),
    ]


def onboarding(db: Session, user: User) -> dict:
    leads = _any(db, select(InstitutionMembership.id).where(
        InstitutionMembership.user_id == user.id,
        InstitutionMembership.status == MEMBERSHIP_ACTIVE,
        InstitutionMembership.role.in_(("owner", "administrator"))))
    if user.role == UserRole.STUDENT:
        role, steps = "student", student_steps(db, user)
    elif leads and user.role != UserRole.TEACHER:
        role, steps = "administrator", administrator_steps(db, user)
    else:
        role, steps = "teacher", teacher_steps(db, user)
    done = sum(step["done"] for step in steps)
    return {"role": role, "steps": steps, "completed": done, "total": len(steps),
            "finished": done == len(steps)}


# ------------------------------------------------------------- summary

def _funnel(db: Session, since: datetime, role: UserRole, stages) -> list[dict]:
    """People who signed up since `since`, and how many of them reached each stage."""
    cohort = select(User.id).where(User.role == role, User.created_at >= since)
    out = [{"stage": "Signed up", "people": db.scalar(
        select(func.count()).select_from(cohort.subquery())) or 0}]
    for label, reached in stages:
        out.append({"stage": label, "people": db.scalar(
            select(func.count()).select_from(cohort.where(reached).subquery())) or 0})
    return out


def summary(db: Session, days: int, institution_id: UUID | None = None) -> dict:
    now = datetime.now(UTC)
    since = now - timedelta(days=days)
    scoped = select(ProductEvent).where(ProductEvent.created_at >= since)
    if institution_id is not None:
        scoped = scoped.where(ProductEvent.institution_id == institution_id)
    events = scoped.subquery()

    def actors_since(start):
        return db.scalar(select(func.count(distinct(events.c.actor))).where(
            events.c.created_at >= start)) or 0

    pages = db.execute(
        select(events.c.path, func.count().label("views"),
               func.count(distinct(events.c.actor)).label("people"))
        .where(events.c.name == "page_view", events.c.path.is_not(None))
        .group_by(events.c.path).order_by(func.count().desc()).limit(15)).all()
    errors = db.execute(
        select(events.c.properties["kind"].astext.label("kind"), func.count())
        .where(events.c.name == "error_shown").group_by("kind")).all()
    daily = db.execute(
        select(func.date_trunc("day", events.c.created_at).label("day"),
               func.count(distinct(events.c.actor)))
        .group_by("day").order_by("day")).all()
    roles = db.execute(
        select(events.c.role, func.count(distinct(events.c.actor)))
        .group_by(events.c.role)).all()

    teacher_courses = select(Course.id).where(Course.teacher_id == User.id)
    result = {
        "days": days,
        "institution_id": str(institution_id) if institution_id else None,
        "active_people": {"day": actors_since(now - timedelta(days=1)),
                          "week": actors_since(now - timedelta(days=7)),
                          "period": actors_since(since)},
        "people_by_role": {role: count for role, count in roles},
        "daily_active": [{"day": day.date().isoformat(), "people": count} for day, count in daily],
        "top_pages": [{"path": path, "views": views, "people": people}
                      for path, views, people in pages],
        "errors_shown": {kind or "unknown": count for kind, count in errors},
    }
    if institution_id is None:
        # Funnels run over sign-ups, which belong to the platform, not to one institution.
        result["funnels"] = {
            "teacher": _funnel(db, since, UserRole.TEACHER, [
                ("Created a course", exists(teacher_courses)),
                ("Confirmed a syllabus", exists(select(SyllabusDocument.id).where(
                    SyllabusDocument.course_id.in_(teacher_courses),
                    SyllabusDocument.confirmed_at.is_not(None)))),
                ("Submitted a lecture", exists(select(Lecture.id).where(
                    Lecture.course_id.in_(teacher_courses)))),
                ("Got notes", exists(select(Lecture.id).where(
                    Lecture.course_id.in_(teacher_courses),
                    Lecture.status == LectureStatus.COMPLETED))),
                ("Has a student", exists(select(course_students.c.student_id).where(
                    course_students.c.course_id.in_(teacher_courses)))),
            ]),
            "student": _funnel(db, since, UserRole.STUDENT, [
                ("Joined a course", exists(select(course_students.c.course_id).where(
                    course_students.c.student_id == User.id))),
                ("Asked the tutor", exists(select(ConversationMessage.id).join(
                    ConversationThread, ConversationThread.id == ConversationMessage.thread_id)
                    .where(ConversationThread.user_id == User.id,
                           ConversationMessage.role == "user"))),
                ("Took a practice test", exists(select(PracticeExam.id).where(
                    PracticeExam.user_id == User.id))),
            ]),
        }
    return result
