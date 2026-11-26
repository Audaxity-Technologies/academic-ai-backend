"""What a teacher sees when they log in, and the progress read for one course.

Two things worth stating about the numbers here.

First, a class being marked completed and its syllabus topics being covered are
different readings and are never merged. A teacher can hold a class and still not
reach the third topic; the schedule says the class happened, the coverage says what
the lecture actually taught. The dashboard reports both, side by side, and the
progress endpoint labels them so nobody reads one as the other.

Second, coverage here is computed with a grouped aggregate rather than by calling the
full per-course coverage report in a loop. The overview is the first screen after
login and may list a dozen courses; the full report loads every topic and every
mapping for each one. The aggregate uses the same weighting as
`coverage_stats` (covered counts one, partially covered counts a half) so the
headline figure on the dashboard matches the detail page a teacher clicks into.
"""
from datetime import date

from sqlalchemy import Integer, case, func, select
from sqlalchemy.orm import Session

from app.core.constants import NoteStatus
from app.models.course import Course, course_students
from app.models.lecture import Lecture
from app.models.note import Note
from app.models.syllabus import SyllabusTopic
from app.models.syllabus_document import SyllabusDocument
from app.models.syllabus_mapping import SyllabusMapping
from app.models.teaching_plan import (
    CLASS_CANCELLED,
    CLASS_COMPLETED,
    CLASS_PLANNED,
    KIND_LECTURE,
    PLAN_APPROVED,
    PLAN_DRAFT,
    PlannedClass,
    PlannedClassTopic,
    TeachingPlan,
)

# The same ranking `app.ai.syllabus.alignment.STATUS_RANK` uses, expressed in SQL.
# "partial" is accepted alongside "partially_covered" because historical rows used the
# shorter spelling and the coverage service still normalises it.
_STATUS_RANK = case(
    (SyllabusMapping.status == "covered", 3),
    (SyllabusMapping.status == "partially_covered", 2),
    (SyllabusMapping.status == "partial", 2),
    (SyllabusMapping.status == "mentioned", 1),
    else_=0,
)


def _coverage_by_course(db: Session, course_ids: list) -> dict:
    """Weighted syllabus coverage per course, against each course's active version.

    One topic contributes at most once no matter how many lectures touched it, taking
    its strongest status, which is what the detailed report does too.
    """
    if not course_ids:
        return {}

    active = select(
        SyllabusDocument.course_id.label("course_id"),
        SyllabusDocument.id.label("document_id"),
    ).where(
        SyllabusDocument.course_id.in_(course_ids),
        SyllabusDocument.is_active.is_(True),
    ).subquery()

    totals = dict(db.execute(
        select(active.c.course_id, func.count(SyllabusTopic.id))
        .join(SyllabusTopic, SyllabusTopic.syllabus_document_id == active.c.document_id)
        .group_by(active.c.course_id)
    ).all())

    # Strongest status per topic first, then weight those per course.
    strongest = select(
        Lecture.course_id.label("course_id"),
        SyllabusMapping.syllabus_topic_id.label("topic_id"),
        func.max(_STATUS_RANK).label("rank"),
    ).join(Lecture, Lecture.id == SyllabusMapping.lecture_id).join(
        SyllabusTopic, SyllabusTopic.id == SyllabusMapping.syllabus_topic_id
    ).join(active, active.c.course_id == Lecture.course_id).where(
        Lecture.course_id.in_(course_ids),
        SyllabusTopic.syllabus_document_id == active.c.document_id,
    ).group_by(Lecture.course_id, SyllabusMapping.syllabus_topic_id).subquery()

    weighted = db.execute(
        select(
            strongest.c.course_id,
            func.sum(case((strongest.c.rank == 3, 1), else_=0).cast(Integer)),
            func.sum(case((strongest.c.rank == 2, 1), else_=0).cast(Integer)),
            func.sum(case((strongest.c.rank == 1, 1), else_=0).cast(Integer)),
        ).group_by(strongest.c.course_id)
    ).all()
    taught = {row[0]: (row[1] or 0, row[2] or 0, row[3] or 0) for row in weighted}

    report = {}
    for course_id, total in totals.items():
        covered, partial, mentioned = taught.get(course_id, (0, 0, 0))
        score = covered + 0.5 * partial
        report[course_id] = {
            "total_topics": total,
            "covered": covered,
            "partially_covered": partial,
            "mentioned": mentioned,
            "not_covered": max(total - covered - partial - mentioned, 0),
            "coverage_percentage": round(100 * score / total, 2) if total else 0.0,
        }
    return report


def _plans_by_course(db: Session, course_ids: list) -> dict:
    """The plan that matters for each course: the approved one, else the newest draft."""
    if not course_ids:
        return {}
    rows = db.scalars(
        select(TeachingPlan)
        .where(
            TeachingPlan.course_id.in_(course_ids),
            TeachingPlan.status.in_((PLAN_APPROVED, PLAN_DRAFT)),
        )
        .order_by(TeachingPlan.course_id, TeachingPlan.version.desc())
    ).all()
    plans = {}
    for plan in rows:
        current = plans.get(plan.course_id)
        if current is None or (
            current.status != PLAN_APPROVED and plan.status == PLAN_APPROVED
        ):
            plans[plan.course_id] = plan
    return plans


def _class_counts(db: Session, plan_ids: list) -> dict:
    if not plan_ids:
        return {}
    rows = db.execute(
        select(
            PlannedClass.teaching_plan_id,
            PlannedClass.status,
            func.count(PlannedClass.id),
        )
        .where(PlannedClass.teaching_plan_id.in_(plan_ids))
        .group_by(PlannedClass.teaching_plan_id, PlannedClass.status)
    ).all()
    counts = {}
    for plan_id, status, total in rows:
        counts.setdefault(plan_id, {})[status] = total
    return counts


def _next_class(db: Session, plan_id, today: date):
    """The next session to teach: the earliest dated class still planned.

    A plan with no dates yet falls back to the lowest unfinished sequence number, so
    a teacher who has not scheduled dates still gets told where they are.
    """
    dated = db.scalars(
        select(PlannedClass)
        .where(
            PlannedClass.teaching_plan_id == plan_id,
            PlannedClass.status == CLASS_PLANNED,
            PlannedClass.scheduled_on.is_not(None),
            PlannedClass.scheduled_on >= today,
        )
        .order_by(PlannedClass.scheduled_on, PlannedClass.sequence)
        .limit(1)
    ).first()
    if dated is not None:
        return dated
    return db.scalars(
        select(PlannedClass)
        .where(
            PlannedClass.teaching_plan_id == plan_id,
            PlannedClass.status == CLASS_PLANNED,
        )
        .order_by(PlannedClass.sequence)
        .limit(1)
    ).first()


def _behind_schedule(db: Session, plan_ids: list, today: date) -> dict:
    """Classes whose date has passed while they are still marked planned."""
    if not plan_ids:
        return {}
    return dict(db.execute(
        select(PlannedClass.teaching_plan_id, func.count(PlannedClass.id))
        .where(
            PlannedClass.teaching_plan_id.in_(plan_ids),
            PlannedClass.status == CLASS_PLANNED,
            PlannedClass.scheduled_on.is_not(None),
            PlannedClass.scheduled_on < today,
        )
        .group_by(PlannedClass.teaching_plan_id)
    ).all())


def teaching_overview(db: Session, teacher, today: date | None = None) -> dict:
    """Every course this teacher owns, with the state of its teaching."""
    today = today or date.today()
    courses = db.scalars(
        select(Course)
        .where(Course.teacher_id == teacher.id)
        .order_by(Course.is_active.desc(), Course.created_at.desc())
    ).all()
    course_ids = [course.id for course in courses]

    students = dict(db.execute(
        select(course_students.c.course_id, func.count(course_students.c.student_id))
        .where(course_students.c.course_id.in_(course_ids))
        .group_by(course_students.c.course_id)
    ).all()) if course_ids else {}

    lectures = dict(db.execute(
        select(Lecture.course_id, func.count(Lecture.id))
        .where(Lecture.course_id.in_(course_ids))
        .group_by(Lecture.course_id)
    ).all()) if course_ids else {}

    # Notes a teacher has not approved yet: the work waiting on them.
    drafts = dict(db.execute(
        select(Lecture.course_id, func.count(Note.id))
        .join(Note, Note.lecture_id == Lecture.id)
        .where(Lecture.course_id.in_(course_ids), Note.status == NoteStatus.DRAFT)
        .group_by(Lecture.course_id)
    ).all()) if course_ids else {}

    syllabus = {
        row[0]: {"document_id": row[1], "version": row[2], "topics": row[3] or 0}
        for row in (db.execute(
            select(
                SyllabusDocument.course_id,
                SyllabusDocument.id,
                SyllabusDocument.version,
                func.count(SyllabusTopic.id),
            )
            .outerjoin(
                SyllabusTopic,
                SyllabusTopic.syllabus_document_id == SyllabusDocument.id,
            )
            .where(
                SyllabusDocument.course_id.in_(course_ids),
                SyllabusDocument.is_active.is_(True),
            )
            .group_by(SyllabusDocument.course_id, SyllabusDocument.id,
                      SyllabusDocument.version)
        ).all() if course_ids else [])
    }

    plans = _plans_by_course(db, course_ids)
    counts = _class_counts(db, [plan.id for plan in plans.values()])
    behind = _behind_schedule(db, [plan.id for plan in plans.values()], today)
    coverage = _coverage_by_course(db, course_ids)

    items = []
    for course in courses:
        plan = plans.get(course.id)
        by_status = counts.get(plan.id, {}) if plan else {}
        total_classes = sum(by_status.values())
        completed = by_status.get(CLASS_COMPLETED, 0)
        upcoming = by_status.get(CLASS_PLANNED, 0)
        nxt = _next_class(db, plan.id, today) if plan else None
        active_syllabus = syllabus.get(course.id)
        items.append({
            "course_id": course.id,
            "name": course.name,
            "code": course.code,
            "semester": course.semester,
            "department": course.department,
            "is_active": course.is_active,
            "start_date": course.start_date,
            "end_date": course.end_date,
            "students": students.get(course.id, 0),
            "lectures": lectures.get(course.id, 0),
            "notes_awaiting_review": drafts.get(course.id, 0),
            "syllabus": {
                "confirmed": active_syllabus is not None,
                "version": active_syllabus["version"] if active_syllabus else None,
                "document_id": active_syllabus["document_id"] if active_syllabus else None,
                "topics": active_syllabus["topics"] if active_syllabus else 0,
            },
            "plan": {
                "plan_id": plan.id if plan else None,
                "status": plan.status if plan else "none",
                "total_classes": total_classes,
                "completed_classes": completed,
                "upcoming_classes": upcoming,
                "cancelled_classes": by_status.get(CLASS_CANCELLED, 0),
                "behind_schedule": behind.get(plan.id, 0) if plan else 0,
            },
            "next_class": {
                "id": nxt.id,
                "sequence": nxt.sequence,
                "title": nxt.title,
                "kind": nxt.kind,
                "scheduled_on": nxt.scheduled_on,
                "duration_minutes": nxt.duration_minutes,
            } if nxt else None,
            # Null rather than zero when there is no confirmed syllabus. A course with
            # no syllabus has no denominator, and reporting 0% would read as "nothing
            # taught" when the truth is "nothing to measure against yet".
            "coverage": coverage.get(course.id),
            # What this course needs next, so the dashboard can be acted on rather
            # than only read. Ordered by what blocks the most.
            "next_step": _next_step(course, active_syllabus, plan, by_status,
                                    drafts.get(course.id, 0)),
        })

    return {
        "courses": items,
        "totals": {
            "courses": len(items),
            "students": sum(students.values()),
            "lectures": sum(lectures.values()),
            "notes_awaiting_review": sum(drafts.values()),
            "classes_behind_schedule": sum(behind.values()),
            "approved_plans": sum(
                1 for plan in plans.values() if plan.status == PLAN_APPROVED
            ),
        },
    }


def _next_step(course, active_syllabus, plan, by_status, draft_notes) -> dict:
    """The single most useful next action for a course, named in plain words."""
    if active_syllabus is None:
        return {"action": "upload_syllabus",
                "label": "Upload the official syllabus"}
    if not course.classes_per_week or not course.class_duration_minutes:
        return {"action": "set_timetable",
                "label": "Add the class timetable so the plan can be estimated"}
    if plan is None:
        return {"action": "propose_plan", "label": "Generate a teaching plan"}
    if plan.status == PLAN_DRAFT:
        return {"action": "approve_plan",
                "label": "Review and approve the proposed plan"}
    if draft_notes:
        return {"action": "review_notes",
                "label": f"Review {draft_notes} lecture note"
                         f"{'' if draft_notes == 1 else 's'}"}
    if by_status.get(CLASS_PLANNED):
        return {"action": "teach_next_class", "label": "Open the next class"}
    return {"action": "none", "label": "Nothing is waiting on you"}


def course_teaching_progress(db: Session, course, today: date | None = None) -> dict:
    """Schedule progress and syllabus progress for one course, reported separately."""
    today = today or date.today()
    plan = _plans_by_course(db, [course.id]).get(course.id)
    if plan is None:
        return {
            "course_id": course.id,
            "plan": None,
            "classes": [],
            "schedule": {"total": 0, "completed": 0, "upcoming": 0, "cancelled": 0,
                         "behind_schedule": 0, "completion_percentage": 0.0},
            "coverage": _coverage_by_course(db, [course.id]).get(course.id),
            "note": "No teaching plan has been created for this course yet.",
        }

    classes = db.scalars(
        select(PlannedClass)
        .where(PlannedClass.teaching_plan_id == plan.id)
        .order_by(PlannedClass.sequence)
    ).all()

    topic_counts = dict(db.execute(
        select(PlannedClassTopic.planned_class_id, func.count(PlannedClassTopic.id))
        .where(PlannedClassTopic.planned_class_id.in_([item.id for item in classes]))
        .group_by(PlannedClassTopic.planned_class_id)
    ).all()) if classes else {}

    lectures = dict(db.execute(
        select(Lecture.planned_class_id, func.count(Lecture.id))
        .where(Lecture.planned_class_id.in_([item.id for item in classes]))
        .group_by(Lecture.planned_class_id)
    ).all()) if classes else {}

    completed = sum(1 for item in classes if item.status == CLASS_COMPLETED)
    cancelled = sum(1 for item in classes if item.status == CLASS_CANCELLED)
    upcoming = sum(1 for item in classes if item.status == CLASS_PLANNED)
    teachable = [item for item in classes if item.status != CLASS_CANCELLED]
    behind = sum(
        1 for item in classes
        if item.status == CLASS_PLANNED and item.scheduled_on
        and item.scheduled_on < today
    )

    return {
        "course_id": course.id,
        "plan": {
            "plan_id": plan.id,
            "status": plan.status,
            "version": plan.version,
            "source": plan.source,
            "assumptions": plan.assumptions or [],
            "basis": plan.basis or {},
        },
        "classes": [{
            "id": item.id,
            "sequence": item.sequence,
            "title": item.title,
            "kind": item.kind,
            "status": item.status,
            "scheduled_on": item.scheduled_on,
            "duration_minutes": item.duration_minutes,
            "topics": topic_counts.get(item.id, 0),
            "lectures": lectures.get(item.id, 0),
            "behind_schedule": (
                item.status == CLASS_PLANNED
                and item.scheduled_on is not None
                and item.scheduled_on < today
            ),
        } for item in classes],
        "schedule": {
            "total": len(classes),
            "lectures_planned": sum(1 for i in classes if i.kind == KIND_LECTURE),
            "completed": completed,
            "upcoming": upcoming,
            "cancelled": cancelled,
            "behind_schedule": behind,
            "completion_percentage": round(
                100 * completed / len(teachable), 2) if teachable else 0.0,
        },
        # Deliberately a separate key with its own wording in the API response. Holding
        # a class is not evidence that its topics were taught.
        "coverage": _coverage_by_course(db, [course.id]).get(course.id),
        "note": ("Schedule completion counts classes you marked as held. Syllabus "
                 "coverage counts topics your recorded lectures actually taught. "
                 "They are different readings and will not match."),
    }
