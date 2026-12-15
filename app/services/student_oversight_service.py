"""How students are getting on, for the person accountable for a department.

The teaching half of oversight already answers "is the syllabus being taught". This
answers the other half, "is it being understood", course by course, under the rules
`institution_academic_service` sets out:

* **Groups, never individuals.** No student is named and no per-student row leaves this
  module. A group smaller than the institution's minimum is withheld, not averaged.
* **Only graded answers count.** Figures come from `topic_mastery`, which is replayed
  from graded questions. Tutor conversations, bookmarks, highlights, flashcards and
  saved notes are private to the student and are not read.
* **Teaching is never used to infer understanding.** A course that has been taught and
  not practised reads as "no evidence yet", not as zero.

A student counts as assessed once at least one topic of the course's current syllabus
has enough evidence to be judged. Earlier syllabus versions are left out, otherwise a
re-uploaded syllabus would count the same answers twice.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.constants import UserRole
from app.models.course import course_students
from app.models.institution import InstitutionSettings
from app.models.syllabus import SyllabusTopic
from app.models.syllabus_document import SyllabusDocument
from app.models.topic_mastery import (
    INSUFFICIENT_EVIDENCE, NOT_ASSESSED, TopicMastery,
)
from app.models.user import User
from app.services.delivery_repository import collect
from app.services.institution_academic_service import MIN_COHORT
from app.services.institution_scope import resolve_scope
from app.services.topic_mastery_service import MasteryThresholds

# "Practised recently" means within this many days.
RECENT_DAYS = 14
# Enough to act on. A longer list is the syllabus again.
WEAKEST_TOPICS = 5

_UNJUDGED = {INSUFFICIENT_EVIDENCE, NOT_ASSESSED}

_BASIS = (
    "Counted from graded answers to questions on each course's current syllabus. "
    "Figures describe groups of students and never name anyone; a group smaller than "
    "{minimum} is not reported. A course nobody has practised yet has no result, "
    "which is not the same as a poor one."
)


def minimum_group(db: Session, institution_id: UUID) -> int:
    """The institution's own privacy floor, never lower than the system's."""
    chosen = db.scalar(select(InstitutionSettings.min_aggregation_size).where(
        InstitutionSettings.institution_id == institution_id))
    return max(MIN_COHORT, chosen or 0)


def student_oversight(db: Session, context, now: datetime | None = None) -> dict:
    """Group progress for every course this viewer oversees."""
    now = now or datetime.now(UTC)
    minimum = minimum_group(db, context.institution_id)
    # The same scoped reader the teaching pages use, so a department head's students
    # are the students of their department's courses.
    courses = collect(db, context)
    course_ids = [course["id"] for course in courses]
    enrolled = _enrolled(db, course_ids)
    rows = _current_rows(db, course_ids, enrolled)
    titles = _titles(db, rows)
    thresholds = MasteryThresholds.from_settings()

    reported = [
        course_progress(course, enrolled.get(course["id"], set()),
                        rows.get(course["id"], []), titles, minimum, thresholds, now)
        for course in courses
    ]
    reported.sort(key=lambda item: (item["name"] or "").casefold())

    everyone = set().union(*enrolled.values()) if enrolled else set()
    recent = {row.user_id for owned in rows.values() for row in owned
              if _is_recent(row, now)}
    assessed = {row.user_id for owned in rows.values() for row in owned
                if row.category not in _UNJUDGED}
    return {
        "generated_at": now.isoformat(),
        "minimum_group": minimum,
        "recent_days": RECENT_DAYS,
        "totals": {
            "courses": len(courses),
            "courses_reported": sum(1 for item in reported if item["reportable"]),
            "enrolled": len(everyone),
            "practised_recently": len(recent),
            "assessed": len(assessed),
        },
        "courses": reported,
        "basis": _BASIS.format(minimum=minimum),
        "scope_restricted": not resolve_scope(db, context).institution_wide,
    }


def course_progress(course: dict, enrolled: set, rows: list, titles: dict,
                    minimum: int, thresholds: MasteryThresholds,
                    now: datetime) -> dict:
    """One course's group figures. Pure, so the withholding rule can be tested alone."""
    judged = [row for row in rows if row.category not in _UNJUDGED]
    by_student: dict = defaultdict(list)
    by_topic: dict = defaultdict(list)
    for row in judged:
        by_student[row.user_id].append(row.estimated_mastery)
        by_topic[row.topic_id].append(row.estimated_mastery)

    reportable = len(by_student) >= minimum
    # Averaged per student first, so one student who practised every topic does not
    # outweigh four who practised one.
    averages = [sum(values) / len(values) for values in by_student.values()]
    support = sum(1 for value in averages if value < thresholds.learning_below)
    secure = sum(1 for value in averages if value >= thresholds.developing_below)

    weakest = sorted(
        ({"topic_id": str(topic_id), "title": titles.get(topic_id, "Untitled topic"),
          "students_assessed": len(values),
          "average_mastery": round(sum(values) / len(values), 4)}
         for topic_id, values in by_topic.items()
         if len(values) >= minimum
         and sum(values) / len(values) < thresholds.developing_below),
        key=lambda topic: (topic["average_mastery"], topic["title"]),
    )[:WEAKEST_TOPICS]

    return {
        "course_id": str(course["id"]),
        "code": course.get("code"),
        "name": course.get("name"),
        "teacher": course.get("teacher"),
        "enrolled": len(enrolled),
        "practised_recently": len({row.user_id for row in rows
                                   if _is_recent(row, now)}),
        "assessed": len(by_student),
        "reportable": reportable,
        "average_mastery": (round(sum(averages) / len(averages), 4)
                            if reportable else None),
        "bands": ({"needs_support": support,
                   "getting_there": len(averages) - support - secure,
                   "secure": secure} if reportable else None),
        "weakest_topics": weakest if reportable else [],
        "coverage": course.get("coverage"),
    }


def _is_recent(row, now: datetime) -> bool:
    when = row.last_attempt_at
    if when is None:
        return False
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return when >= now - timedelta(days=RECENT_DAYS)


def _enrolled(db: Session, course_ids: list[UUID]) -> dict[UUID, set[UUID]]:
    """Who is enrolled now. Someone who has left a course is not part of its group."""
    found: dict[UUID, set[UUID]] = defaultdict(set)
    if course_ids:
        for course_id, student_id in db.execute(
            select(course_students.c.course_id, course_students.c.student_id)
            .join(User, User.id == course_students.c.student_id)
            .where(course_students.c.course_id.in_(course_ids),
                   User.role == UserRole.STUDENT)):
            found[course_id].add(student_id)
    return found


def _current_rows(db: Session, course_ids: list[UUID],
                  enrolled: dict[UUID, set[UUID]]) -> dict[UUID, list]:
    """Answered topics of each course's current syllabus, by enrolled students."""
    found: dict[UUID, list] = defaultdict(list)
    if not course_ids:
        return found
    active = dict(db.execute(
        select(SyllabusDocument.course_id, SyllabusDocument.id)
        .where(SyllabusDocument.course_id.in_(course_ids),
               SyllabusDocument.is_active.is_(True))).all())
    for row in db.scalars(select(TopicMastery).where(
            TopicMastery.course_id.in_(course_ids), TopicMastery.attempts > 0)):
        if (row.syllabus_document_id == active.get(row.course_id)
                and row.user_id in enrolled.get(row.course_id, ())):
            found[row.course_id].append(row)
    return found


def _titles(db: Session, rows: dict[UUID, list]) -> dict[UUID, str]:
    wanted = {row.topic_id for owned in rows.values() for row in owned}
    if not wanted:
        return {}
    return dict(db.execute(select(SyllabusTopic.id, SyllabusTopic.title)
                           .where(SyllabusTopic.id.in_(wanted))).all())
