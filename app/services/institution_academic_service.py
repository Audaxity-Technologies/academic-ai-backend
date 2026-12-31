"""Where the institutional hierarchy meets the academic engine.

The hierarchy on its own is a set of administrative tables. This module is the join: it
attaches an existing `Course` to an institution and an academic group, and it reports what
that institution's teaching and learning actually look like — from the same coverage and
mastery services the teacher and student screens use, never from a second calculation.

Three rules it does not bend.

**Teaching coverage and student mastery stay apart.** Coverage answers "was this taught",
from lecture-to-syllabus alignment. Mastery answers "can students show they understood",
from graded answers. Neither is computed from the other, and they are reported as two
blocks that are never summed.

**Private student work is never aggregated into view.** AI tutor conversations, bookmarks,
flashcard decks, study plans and notes a student saved are personal. Nothing here reads
them. Only mastery rows — which exist precisely to be reported — are aggregated, and only
in cohorts.

**A cohort smaller than `MIN_COHORT` is withheld.** An average over four students is four
students' records wearing an average's clothes. The sample size is always shown, so a
number is never read as describing more students than it does.
"""
from collections import Counter
from datetime import UTC, datetime
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import func, select

from app.core.constants import NoteStatus, UserRole
from app.models.academic_structure import (
    STATUS_ACTIVE as STRUCTURE_ACTIVE,
    AcademicGroup,
    Campus,
    Department,
)
from app.models.course import Course, course_students
from app.models.institution import (
    MEMBERSHIP_ACTIVE,
    InstitutionMembership,
)
from app.models.lecture import Lecture
from app.models.note import Note
from app.models.syllabus_document import SyllabusDocument
from app.models.topic_mastery import MASTERY_CATEGORIES, TopicMastery
from app.models.user import User
from app.services.institution_scope import resolve_scope

# Below this many assessed students, a cohort aggregate is withheld rather than averaged.
MIN_COHORT = 5


def _scope_courses(stmt, scope):
    """Restrict a course query to the groups this caller may see."""
    if scope.institution_wide:
        return stmt
    allowed = scope.group_filter() or set()
    if not allowed:
        # A member with no scope sees no institutional courses. An impossible filter,
        # not a skipped one.
        return stmt.where(Course.id.is_(None))
    return stmt.where(Course.academic_group_id.in_(list(allowed)))


def attach_course(db, context, course_id: UUID, group_id: UUID | None) -> Course:
    """Place an existing course inside this institution's academic hierarchy.

    The course keeps its identity, its teacher, its students, its lectures, its syllabus
    and every student's mastery. Only its place in the structure changes.
    """
    course = db.get(Course, course_id)
    if course is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Course not found")
    if course.institution_id not in (None, context.institution_id):
        # Already claimed by another institution: this is a tenant boundary, so it reads
        # as not found rather than confirming the course exists elsewhere.
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Course not found")

    # An independent course belongs to its teacher. Adopting it is allowed only when
    # that teacher has joined this institution: without the check, anyone could
    # register, create an institution, and claim a course whose id they had seen —
    # reading its published notes and locking its students out, since enrolment then
    # requires membership of the new institution. Found by the 2026-12 audit.
    if course.institution_id is None and db.scalar(
            select(InstitutionMembership.id).where(
                InstitutionMembership.institution_id == context.institution_id,
                InstitutionMembership.user_id == course.teacher_id,
                InstitutionMembership.status == MEMBERSHIP_ACTIVE)) is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, "Course not found")

    # A course code is unique inside an institution. Two independent courses
    # may share one — that is now allowed — so adopting the second of them has
    # to be refused in words rather than as a database error.
    if course.institution_id is None:
        clash = db.scalar(
            select(Course).where(
                Course.institution_id == context.institution_id,
                Course.code == course.code,
                Course.id != course.id))
        if clash is not None:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f'This institution already has a course with the code '
                f'"{course.code}" ({clash.name}). Change one of the codes '
                f'before adding this course.')

    if group_id is None:
        course.institution_id = context.institution_id
        course.academic_group_id = None
        db.commit()
        db.refresh(course)
        return course

    group = db.get(AcademicGroup, group_id)
    if group is None or group.institution_id != context.institution_id:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            "Academic group does not belong to this institution")
    if group.status != STRUCTURE_ACTIVE:
        # Archived structure must not receive new academic activity.
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"Academic group is {group.status}")
    scope = resolve_scope(db, context)
    if not scope.institution_wide and group_id not in scope.group_filter():
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "You do not have access to that academic group")

    course.institution_id = context.institution_id
    course.academic_group_id = group_id
    db.commit()
    db.refresh(course)
    return course


def detach_course(db, context, course_id: UUID) -> Course:
    """Remove a course from the hierarchy without touching any academic record."""
    course = db.get(Course, course_id)
    if course is None or course.institution_id != context.institution_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Course not found")
    course.institution_id = None
    course.academic_group_id = None
    db.commit()
    db.refresh(course)
    return course


def institution_courses(db, context, *, group_id=None, limit=50, offset=0) -> dict:
    """Courses of this institution the caller may see, with their teaching activity."""
    scope = resolve_scope(db, context)
    stmt = select(Course).where(Course.institution_id == context.institution_id)
    if group_id is not None:
        stmt = stmt.where(Course.academic_group_id == group_id)
    stmt = _scope_courses(stmt, scope)
    total = db.scalar(stmt.with_only_columns(func.count()).order_by(None)) or 0
    courses = list(db.scalars(stmt.order_by(Course.name, Course.id)
                              .offset(offset).limit(limit)))
    return {
        "items": [describe_course(db, course) for course in courses],
        "total": total, "limit": limit, "offset": offset,
        "scope_restricted": not scope.institution_wide,
    }


def describe_course(db, course: Course) -> dict:
    """What a course looks like to an institution: structure and teaching activity."""
    group = (db.get(AcademicGroup, course.academic_group_id)
             if course.academic_group_id else None)
    teacher = db.get(User, course.teacher_id) if course.teacher_id else None
    lectures = db.scalar(select(func.count()).select_from(Lecture)
                         .where(Lecture.course_id == course.id)) or 0
    published = db.scalar(
        select(func.count()).select_from(Note)
        .join(Lecture, Lecture.id == Note.lecture_id)
        .where(Lecture.course_id == course.id,
               Note.status == NoteStatus.APPROVED)) or 0
    students = db.scalar(select(func.count()).select_from(course_students)
                         .where(course_students.c.course_id == course.id)) or 0
    syllabus = db.scalar(
        select(func.count()).select_from(SyllabusDocument)
        .where(SyllabusDocument.course_id == course.id,
               SyllabusDocument.is_active.is_(True))) or 0
    return {
        "course_id": course.id, "name": course.name, "code": course.code,
        "academic_group_id": course.academic_group_id,
        "academic_group": group.name if group else None,
        "teacher_id": course.teacher_id,
        "teacher_name": teacher.full_name if teacher else None,
        "students": students, "lectures": lectures,
        "published_notes": published,
        "has_confirmed_syllabus": syllabus > 0,
    }


def academic_overview(db, context) -> dict:
    """What this institution's teaching and learning actually show.

    Every figure is counted from records that already exist. Where there is not enough
    to say anything, the response says so rather than producing a number.
    """
    scope = resolve_scope(db, context)
    institution_id = context.institution_id
    now = datetime.now(UTC)

    def count(model, *conditions):
        return db.scalar(select(func.count()).select_from(model)
                         .where(model.institution_id == institution_id,
                                *conditions)) or 0

    course_stmt = _scope_courses(
        select(Course).where(Course.institution_id == institution_id), scope)
    courses = list(db.scalars(course_stmt))
    course_ids = [course.id for course in courses]

    members = db.scalar(select(func.count()).select_from(InstitutionMembership).where(
        InstitutionMembership.institution_id == institution_id,
        InstitutionMembership.status == MEMBERSHIP_ACTIVE)) or 0

    teaching = teaching_activity(db, course_ids)
    mastery = cohort_mastery(db, course_ids)

    return {
        "institution_id": institution_id,
        "generated_at": now,
        "scope_restricted": not scope.institution_wide,
        "structure": {
            "campuses": count(Campus, Campus.status == STRUCTURE_ACTIVE),
            "departments": count(Department, Department.status == STRUCTURE_ACTIVE),
            "academic_groups": count(AcademicGroup,
                                     AcademicGroup.status == STRUCTURE_ACTIVE),
            "active_members": members,
            "courses": len(courses),
            "courses_in_a_group": sum(1 for course in courses
                                      if course.academic_group_id),
        },
        # What was taught. Never mixed with what was understood.
        "teaching": teaching,
        # What students demonstrated, in cohorts, or withheld as too small to report.
        "mastery": mastery,
        "minimum_cohort": MIN_COHORT,
    }


def teaching_activity(db, course_ids) -> dict:
    """Lectures delivered and material published. Says nothing about understanding."""
    if not course_ids:
        return {"lectures": 0, "published_notes": 0, "courses_with_syllabus": 0,
                "courses_with_lectures": 0, "has_activity": False}
    lectures = db.scalar(select(func.count()).select_from(Lecture)
                         .where(Lecture.course_id.in_(course_ids))) or 0
    published = db.scalar(
        select(func.count()).select_from(Note)
        .join(Lecture, Lecture.id == Note.lecture_id)
        .where(Lecture.course_id.in_(course_ids),
               Note.status == NoteStatus.APPROVED)) or 0
    with_syllabus = db.scalar(
        select(func.count(func.distinct(SyllabusDocument.course_id)))
        .where(SyllabusDocument.course_id.in_(course_ids),
               SyllabusDocument.is_active.is_(True))) or 0
    with_lectures = db.scalar(
        select(func.count(func.distinct(Lecture.course_id)))
        .where(Lecture.course_id.in_(course_ids))) or 0
    return {"lectures": lectures, "published_notes": published,
            "courses_with_syllabus": with_syllabus,
            "courses_with_lectures": with_lectures,
            "has_activity": bool(lectures or published)}


def cohort_mastery(db, course_ids) -> dict:
    """Aggregate mastery per course, withheld below the cohort floor.

    Reads only `topic_mastery`, which exists to be reported. No conversation, bookmark,
    flashcard, plan or personal note is touched, and no individual student appears.
    """
    if not course_ids:
        return {"courses": [], "assessed_students": 0, "reportable_courses": 0,
                "has_evidence": False,
                "note": "No courses are attached to this institution yet."}
    rows = list(db.scalars(select(TopicMastery).where(
        TopicMastery.course_id.in_(course_ids), TopicMastery.attempts > 0)))
    by_course: dict[UUID, list[TopicMastery]] = {}
    for row in rows:
        by_course.setdefault(row.course_id, []).append(row)

    names = dict(db.execute(select(Course.id, Course.name)
                            .where(Course.id.in_(course_ids))).all())
    reported = []
    for course_id in course_ids:
        owned = by_course.get(course_id, [])
        students = {row.user_id for row in owned}
        reportable = len(students) >= MIN_COHORT
        counts = Counter(row.category for row in owned)
        reported.append({
            "course_id": course_id, "name": names.get(course_id),
            "assessed_students": len(students),
            "sample_size": len(students),
            "reportable": reportable,
            "average_estimated_mastery": (
                round(sum(row.estimated_mastery for row in owned) / len(owned), 4)
                if reportable and owned else None),
            "categories": ({name: counts[name] for name in MASTERY_CATEGORIES}
                           if reportable else
                           {name: 0 for name in MASTERY_CATEGORIES}),
            "note": (None if reportable else
                     f"{len(students)} student"
                     f"{'' if len(students) == 1 else 's'} assessed, fewer than the "
                     f"{MIN_COHORT} needed to report a cohort figure."),
        })
    assessed = len({row.user_id for row in rows})
    return {
        "courses": reported,
        "assessed_students": assessed,
        "reportable_courses": sum(1 for item in reported if item["reportable"]),
        "has_evidence": bool(rows),
        "note": (None if rows else
                 "Not enough assessment data yet. Mastery appears once students have "
                 "answered questions attributed to a syllabus topic."),
    }


def institution_people(db, context) -> dict:
    """Who belongs to this institution, by membership role. No private activity."""
    rows = db.execute(
        select(InstitutionMembership.role, InstitutionMembership.status,
               func.count(InstitutionMembership.id))
        .where(InstitutionMembership.institution_id == context.institution_id)
        .group_by(InstitutionMembership.role, InstitutionMembership.status)
    ).all()
    summary: dict[str, dict[str, int]] = {}
    for role, state, total in rows:
        summary.setdefault(role, {})[state] = total
    teachers = db.scalar(
        select(func.count(func.distinct(Course.teacher_id)))
        .where(Course.institution_id == context.institution_id)) or 0
    learners = db.scalar(
        select(func.count(func.distinct(course_students.c.student_id)))
        .select_from(course_students)
        .join(Course, Course.id == course_students.c.course_id)
        .where(Course.institution_id == context.institution_id)) or 0
    return {"memberships": summary, "teaching_in_courses": teachers,
            "enrolled_learners": learners}
