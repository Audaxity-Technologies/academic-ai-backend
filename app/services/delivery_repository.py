"""Reading what the delivery dashboard needs, in a handful of queries rather than N+1.

Kept apart from `delivery_health_service` on purpose: that module decides what the
numbers mean and is pure, so it can be tested without a database. This one only fetches,
and the only judgement it makes is which courses the viewer is allowed to see — which it
delegates to `institution_scope`, the same resolver every other institutional read uses.
"""
from __future__ import annotations

from datetime import date, datetime
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.constants import NoteStatus
from app.models.academic_structure import AcademicGroup, AcademicTerm, AcademicYear
from app.models.course import Course, course_students
from app.models.lecture import Lecture
from app.models.note import Note
from app.models.syllabus_document import SyllabusDocument
from app.models.user import User
from app.services.institution_scope import resolve_scope
from app.services.teaching_dashboard_service import _coverage_by_course


def _as_date(value: datetime | date | None) -> date | None:
    if value is None:
        return None
    return value.date() if isinstance(value, datetime) else value


def _scoped_courses(db: Session, context) -> list[Course]:
    """Courses this viewer may see, which is never more than their scope allows."""
    scope = resolve_scope(db, context)
    stmt = select(Course).where(Course.institution_id == context.institution_id)
    if not scope.institution_wide:
        allowed = scope.group_ids
        if not allowed:
            return []
        # Filtered before anything is counted, so a department head's totals are
        # their department's totals and not the institution's.
        stmt = stmt.where(Course.academic_group_id.in_(list(allowed)))
    return list(db.scalars(stmt))


def collect(db: Session, context) -> list[dict]:
    """One dict per visible course, shaped for `delivery_health_service.collect`."""
    courses = _scoped_courses(db, context)
    if not courses:
        return []
    course_ids = [course.id for course in courses]

    teachers = {
        user.id: user.full_name or user.email
        for user in db.scalars(select(User).where(
            User.id.in_({course.teacher_id for course in courses})))
    }

    # Lecture dates per course, in one query. These drive delivery counts, the
    # silence check and the course's own cadence, so they are fetched rather than
    # counted — a count cannot tell you the rhythm.
    lecture_dates: dict[UUID, list[date]] = {}
    for course_id, created in db.execute(
        select(Lecture.course_id, Lecture.created_at)
        .where(Lecture.course_id.in_(course_ids))
    ):
        when = _as_date(created)
        if when:
            lecture_dates.setdefault(course_id, []).append(when)

    # When notes were approved, not merely how many. Approval dates are what make the
    # timeline able to show teaching and publishing as two separate rhythms.
    published_dates: dict[UUID, list[date]] = {}
    for course_id, updated in db.execute(
        select(Lecture.course_id, Note.updated_at)
        .join(Note, Note.lecture_id == Lecture.id)
        .where(Lecture.course_id.in_(course_ids),
               Note.status == NoteStatus.APPROVED)
    ):
        when = _as_date(updated)
        if when:
            published_dates.setdefault(course_id, []).append(when)

    # When each class still waiting for its notes was taught. Kept by the date of the
    # class, so a week can say how many of its own classes reached students.
    waiting_dates: dict[UUID, list[date]] = {}
    for course_id, created in db.execute(
        select(Lecture.course_id, Lecture.created_at)
        .outerjoin(Note, Note.lecture_id == Lecture.id)
        .where(Lecture.course_id.in_(course_ids),
               or_(Note.id.is_(None), Note.status != NoteStatus.APPROVED))
    ):
        when = _as_date(created)
        if when:
            waiting_dates.setdefault(course_id, []).append(when)

    # Enrolment, straight off the association table. Used only to show how many
    # students a delivery problem affects — it is never joined to anything about an
    # individual's work.
    students = dict(db.execute(
        select(course_students.c.course_id,
               func.count(course_students.c.student_id))
        .where(course_students.c.course_id.in_(course_ids))
        .group_by(course_students.c.course_id)
    ).all())

    syllabus = {
        course_id for course_id in db.scalars(
            select(func.distinct(SyllabusDocument.course_id))
            .where(SyllabusDocument.course_id.in_(course_ids),
                   SyllabusDocument.is_active.is_(True)))
    }
    coverage = _coverage(db, course_ids, syllabus)
    terms = _terms(db, courses)

    return [
        {
            "id": course.id,
            "code": course.code,
            "name": course.name,
            "teacher": teachers.get(course.teacher_id),
            "teacher_id": course.teacher_id,
            "students": students.get(course.id, 0),
            "lectures": len(lecture_dates.get(course.id, [])),
            "published": len(published_dates.get(course.id, [])),
            "lecture_dates": lecture_dates.get(course.id, []),
            "published_dates": published_dates.get(course.id, []),
            "waiting_dates": waiting_dates.get(course.id, []),
            "has_syllabus": course.id in syllabus,
            "coverage": coverage.get(course.id),
            "term_start": terms.get(course.id, (None, None))[0],
            "term_end": terms.get(course.id, (None, None))[1],
        }
        for course in courses
    ]


def _coverage(db: Session, course_ids: list[UUID],
              with_syllabus: set[UUID]) -> dict[UUID, float]:
    """Each course's syllabus coverage, as a fraction, against its active syllabus.

    The same measure the teacher sees on the course's progress page — topics of the
    active syllabus version, each counted once at its strongest status, taught
    counting one and partly taught a half — so a director and the teacher never
    read two different figures for one course.

    It used to count distinct topics mapped by any lecture over the topics of the
    active version. Topics from earlier syllabus versions counted in the first and
    not the second, so a course with a few re-uploads reported 100% coverage after
    one lecture.

    Only for courses that have an active syllabus. A course without one gets no entry
    rather than a zero, because "no topics covered" and "no topic list" are different
    statements and only the first is a problem with delivery.
    """
    wanted = [course_id for course_id in course_ids if course_id in with_syllabus]
    if not wanted:
        return {}
    report = _coverage_by_course(db, wanted)
    return {
        course_id: min(1.0, figures["coverage_percentage"] / 100)
        for course_id, figures in report.items()
        if figures["total_topics"]
    }


def _terms(db: Session, courses: list[Course]) -> dict[UUID, tuple[date | None,
                                                                   date | None]]:
    """Each course's delivery window: its own dates, else its academic group's.

    A course's own start and end dates come first when both are set. They are the
    dates its teaching plan is scheduled against, so coverage is judged against the
    calendar the teacher actually planned to. Falling back to the group's calendar
    first meant a course running 30 November to 22 March, attached to a group with
    only a calendar year, was reported six days in as "93% of term gone" and far
    behind, while its own plan said it was on schedule.

    Without its own dates a course uses the term of the group it is delivered to,
    then that group's academic year. A course with neither has no calendar and is
    reported as having none. That is why `schedule_measurable` exists on the
    dashboard: an institution where most courses have no dates cannot answer "are
    we on schedule" at all, and the head of department should be told that rather
    than shown a number.
    """
    windows: dict[UUID, tuple[date | None, date | None]] = {}
    group_ids = {course.academic_group_id for course in courses
                 if course.academic_group_id
                 and not (course.start_date and course.end_date)}
    if group_ids:
        for group_id, term_start, term_end, year_start, year_end in db.execute(
            select(AcademicGroup.id,
                   AcademicTerm.start_date, AcademicTerm.end_date,
                   AcademicYear.start_date, AcademicYear.end_date)
            .outerjoin(AcademicTerm, AcademicTerm.id == AcademicGroup.academic_term_id)
            .outerjoin(AcademicYear, AcademicYear.id == AcademicGroup.academic_year_id)
            .where(AcademicGroup.id.in_(list(group_ids)))
        ):
            # The term is the right window where there is one, because coverage is
            # planned per term. The academic year is a usable fallback — a coarser
            # calendar is still a calendar, and better than refusing to answer.
            if term_start and term_end:
                windows[group_id] = (term_start, term_end)
            else:
                windows[group_id] = (year_start, year_end)

    result: dict[UUID, tuple[date | None, date | None]] = {}
    for course in courses:
        if course.start_date and course.end_date:
            result[course.id] = (course.start_date, course.end_date)
        elif course.academic_group_id:
            result[course.id] = windows.get(course.academic_group_id, (None, None))
    return result
