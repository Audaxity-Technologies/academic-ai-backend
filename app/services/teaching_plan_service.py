"""Persisting, editing and approving a teaching plan.

The rules this service exists to enforce:

An AI proposal is never the official schedule. `propose` always writes a draft. Only
`approve` makes a plan official, and only one plan per course can be approved at a
time, which the database enforces with a partial unique index rather than a check
this service could race against.

A teacher can edit an approved plan. That is deliberate: syllabuses slip, classes get
cancelled, and a plan that cannot be corrected after approval would be abandoned by
week three. Approval marks which plan is the official one, not that it is frozen.

Re-proposing never destroys what is approved. A new proposal supersedes any earlier
*draft* and leaves the approved plan in place until the teacher approves the new one.

Sequence numbers are contiguous from 1. Renumbering happens in two phases because
(plan, sequence) is unique and a one-pass shift collides with itself.
"""
import logging
from datetime import date, datetime, timezone
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.orm import Session, joinedload

from app.ai.planner.estimation import propose_plan, session_dates
from app.models.syllabus import SyllabusTopic
from app.models.syllabus_unit import SyllabusUnit
from app.models.teaching_plan import (
    CLASS_CANCELLED,
    CLASS_COMPLETED,
    CLASS_PLANNED,
    KIND_LECTURE,
    PLAN_APPROVED,
    PLAN_DRAFT,
    PLAN_SUPERSEDED,
    SOURCE_TEACHER,
    PlannedClass,
    PlannedClassTopic,
    TeachingPlan,
)
from app.services.syllabus_alignment_service import active_version

logger = logging.getLogger(__name__)

MAX_CLASSES = 400


class PlanConflict(ValueError):
    """The plan cannot be changed in the way that was asked."""


class TeachingPlanService:
    def __init__(self, db: Session):
        self.db = db

    # ---- reading -------------------------------------------------------------

    def current_plan(self, course_id: UUID) -> TeachingPlan | None:
        """The plan that matters: the approved one, else the newest live draft."""
        approved = self.db.scalar(
            select(TeachingPlan).where(
                TeachingPlan.course_id == course_id,
                TeachingPlan.status == PLAN_APPROVED,
            )
        )
        if approved is not None:
            return approved
        return self.db.scalar(
            select(TeachingPlan)
            .where(
                TeachingPlan.course_id == course_id,
                TeachingPlan.status == PLAN_DRAFT,
            )
            .order_by(TeachingPlan.version.desc())
            .limit(1)
        )

    def get_plan(self, course_id: UUID, plan_id: UUID | None = None) -> TeachingPlan:
        plan = (
            self.db.get(TeachingPlan, plan_id) if plan_id else self.current_plan(course_id)
        )
        if plan is None or plan.course_id != course_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="This course has no teaching plan yet.",
            )
        return plan

    def classes(self, plan: TeachingPlan) -> list[PlannedClass]:
        return list(self.db.scalars(
            select(PlannedClass)
            .where(PlannedClass.teaching_plan_id == plan.id)
            .options(
                joinedload(PlannedClass.topics).joinedload(
                    PlannedClassTopic.syllabus_topic
                )
            )
            .order_by(PlannedClass.sequence)
        ).unique())

    def get_class(self, planned_class_id: UUID) -> PlannedClass:
        planned = self.db.get(PlannedClass, planned_class_id)
        if planned is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Planned class not found.",
            )
        return planned

    # ---- proposing -----------------------------------------------------------

    def syllabus_inputs(self, course) -> tuple[UUID, list, list]:
        """The confirmed syllabus this plan must be built from.

        A plan is only ever built from a confirmed version. Planning against an
        unconfirmed draft would schedule topics that may still be edited or removed.
        """
        version = active_version(self.db, course.id)
        if version is None:
            raise PlanConflict(
                "Confirm a syllabus version for this course before planning classes."
            )
        topics, units = self._version_contents(version)
        if not topics:
            raise PlanConflict("The confirmed syllabus has no topics to plan.")
        return version, topics, units

    def editable_topics(self, course) -> tuple[UUID, list, list]:
        """The topics the plan editor may allocate to a class.

        A plan keeps the syllabus version it was built from, and its classes may
        only hold that version's topics (`set_class_topics` enforces it). After a
        newer syllabus is confirmed, offering the newer topics would show every
        class as empty and refuse every addition, so the editor gets the plan's own
        version. With no plan yet, it is the confirmed version a plan would use.
        """
        plan = self.current_plan(course.id)
        if plan is None:
            return self.syllabus_inputs(course)
        topics, units = self._version_contents(plan.syllabus_document_id)
        return plan.syllabus_document_id, topics, units

    def _version_contents(self, version: UUID) -> tuple[list, list]:
        topics = list(self.db.scalars(
            select(SyllabusTopic)
            .where(SyllabusTopic.syllabus_document_id == version)
            .order_by(SyllabusTopic.position, SyllabusTopic.id)
        ))
        units = list(self.db.scalars(
            select(SyllabusUnit)
            .where(SyllabusUnit.syllabus_document_id == version)
            .order_by(SyllabusUnit.position)
        ))
        return topics, units

    def propose(self, course, holidays: set[date] | None = None,
                use_model: bool = True) -> TeachingPlan:
        """Build and store a draft plan. Never touches an approved plan."""
        if not course.class_duration_minutes or not course.classes_per_week:
            raise PlanConflict(
                "Set the class length and how many classes a week this course has "
                "before generating a plan."
            )
        version, topics, units = self.syllabus_inputs(course)
        proposal = propose_plan(course, topics, units, holidays=holidays,
                                use_model=use_model)
        if len(proposal.classes) > MAX_CLASSES:
            raise PlanConflict(
                f"This syllabus produced {len(proposal.classes)} sessions, beyond the "
                f"{MAX_CLASSES} this planner supports. Split the course."
            )

        # Earlier drafts step aside. The approved plan, if any, stays approved until
        # the teacher approves this one.
        self.db.execute(
            update(TeachingPlan)
            .where(
                TeachingPlan.course_id == course.id,
                TeachingPlan.status == PLAN_DRAFT,
            )
            .values(status=PLAN_SUPERSEDED)
        )
        latest = self.db.scalar(
            select(TeachingPlan.version)
            .where(TeachingPlan.course_id == course.id)
            .order_by(TeachingPlan.version.desc())
            .limit(1)
        )
        plan = TeachingPlan(
            course_id=course.id,
            syllabus_document_id=version,
            version=(latest or 0) + 1,
            status=PLAN_DRAFT,
            source=proposal.basis.get("allocation", "ai"),
            assumptions=proposal.assumptions,
            basis=proposal.basis,
        )
        self.db.add(plan)
        self.db.flush()

        for sequence, item in enumerate(proposal.classes, 1):
            planned = PlannedClass(
                teaching_plan_id=plan.id,
                sequence=sequence,
                title=item.title[:255],
                kind=item.kind,
                scheduled_on=item.scheduled_on,
                duration_minutes=item.duration_minutes,
                objectives=item.objectives,
                teaching_notes=item.teaching_notes,
            )
            self.db.add(planned)
            self.db.flush()
            for position, topic in enumerate(item.topics):
                self.db.add(PlannedClassTopic(
                    planned_class_id=planned.id,
                    syllabus_topic_id=topic.topic_id,
                    position=position,
                    allocated_minutes=topic.minutes,
                    source=plan.source,
                ))
        self.db.commit()
        self.db.refresh(plan)
        return plan

    def approve(self, plan: TeachingPlan, user) -> TeachingPlan:
        if plan.status == PLAN_APPROVED:
            return plan
        if plan.status == PLAN_SUPERSEDED:
            raise PlanConflict(
                "This plan was replaced by a newer proposal. Approve the current one."
            )
        if not self.db.scalar(
            select(PlannedClass.id)
            .where(PlannedClass.teaching_plan_id == plan.id)
            .limit(1)
        ):
            raise PlanConflict("A plan with no classes cannot be approved.")
        # The previously approved plan becomes superseded in the same transaction, so
        # the partial unique index never sees two approved plans for one course.
        self.db.execute(
            update(TeachingPlan)
            .where(
                TeachingPlan.course_id == plan.course_id,
                TeachingPlan.status == PLAN_APPROVED,
                TeachingPlan.id != plan.id,
            )
            .values(status=PLAN_SUPERSEDED)
        )
        plan.status = PLAN_APPROVED
        plan.approved_at = datetime.now(timezone.utc)
        plan.approved_by = user.id
        self.db.commit()
        self.db.refresh(plan)
        return plan

    # ---- editing -------------------------------------------------------------

    def _apply_order(self, rows: list[PlannedClass]) -> None:
        """Number `rows` 1..n in the order given, in two phases.

        (teaching_plan_id, sequence) is unique and not deferred, and SQLAlchemy
        batches the UPDATEs into one executemany whose internal order is its own
        business. So any single pass that shifts numbers within the occupied range
        can collide with itself — which it did. Moving every row to a negative
        number first vacates the whole range, so the second pass always lands on
        free numbers whatever order the driver applies them in.
        """
        for index, row in enumerate(rows, 1):
            row.sequence = -index
        self.db.flush()
        for index, row in enumerate(rows, 1):
            row.sequence = index
        self.db.flush()

    def _renumber(self, plan: TeachingPlan) -> None:
        """Make sequences contiguous from 1, keeping the current order."""
        self._apply_order(list(self.db.scalars(
            select(PlannedClass)
            .where(PlannedClass.teaching_plan_id == plan.id)
            .order_by(PlannedClass.sequence, PlannedClass.created_at)
        )))

    def add_class(self, plan: TeachingPlan, *, title: str, kind: str = KIND_LECTURE,
                  after_sequence: int | None = None, duration_minutes: int | None = None,
                  scheduled_on: date | None = None,
                  objectives: list[str] | None = None) -> PlannedClass:
        existing = self.classes(plan)
        if len(existing) >= MAX_CLASSES:
            raise PlanConflict(f"A plan cannot hold more than {MAX_CLASSES} classes.")

        planned = PlannedClass(
            teaching_plan_id=plan.id,
            # Parked on the first free number, then moved into position by the
            # two-phase renumber below.
            sequence=len(existing) + 1,
            title=title[:255],
            kind=kind,
            duration_minutes=(
                duration_minutes or plan.course.class_duration_minutes or 60
            ),
            scheduled_on=scheduled_on,
            objectives=objectives or [],
        )
        self.db.add(planned)
        self.db.flush()

        if after_sequence is None:
            order = [*existing, planned]
        else:
            cut = min(max(after_sequence, 0), len(existing))
            order = [*existing[:cut], planned, *existing[cut:]]
        self._apply_order(order)
        self.db.commit()
        self.db.refresh(planned)
        return planned

    def update_class(self, planned: PlannedClass, data) -> PlannedClass:
        fields = data.model_fields_set
        if "title" in fields and data.title is not None:
            planned.title = data.title[:255]
        if "kind" in fields and data.kind is not None:
            planned.kind = data.kind
        if "duration_minutes" in fields and data.duration_minutes is not None:
            planned.duration_minutes = data.duration_minutes
        if "scheduled_on" in fields:
            planned.scheduled_on = data.scheduled_on
        if "objectives" in fields and data.objectives is not None:
            planned.objectives = [text[:500] for text in data.objectives]
        if "teaching_notes" in fields:
            planned.teaching_notes = data.teaching_notes
        if "status" in fields and data.status is not None:
            self._set_status(planned, data.status)
        self.db.commit()
        self.db.refresh(planned)
        return planned

    def _set_status(self, planned: PlannedClass, new_status: str) -> None:
        if new_status == CLASS_COMPLETED:
            planned.status = CLASS_COMPLETED
            planned.completed_at = planned.completed_at or datetime.now(timezone.utc)
        elif new_status in (CLASS_PLANNED, CLASS_CANCELLED):
            planned.status = new_status
            planned.completed_at = None
        else:
            raise PlanConflict(f"Unknown class status: {new_status}")

    def delete_class(self, planned: PlannedClass) -> None:
        plan = planned.plan
        self.db.delete(planned)
        self.db.flush()
        self._renumber(plan)
        self.db.commit()

    def set_class_topics(self, planned: PlannedClass, topic_ids: list[UUID]) -> PlannedClass:
        """Replace the topics allocated to one class.

        Every topic must belong to this course's confirmed syllabus. Anything else
        would attach a class to another course's syllabus, which the foreign key
        allows but the product must not.
        """
        plan = planned.plan
        allowed = set(self.db.scalars(
            select(SyllabusTopic.id).where(
                SyllabusTopic.course_id == plan.course_id,
                SyllabusTopic.syllabus_document_id == plan.syllabus_document_id,
            )
        ))
        unknown = [str(item) for item in topic_ids if item not in allowed]
        if unknown:
            raise PlanConflict(
                "These topics are not part of this course's confirmed syllabus: "
                + ", ".join(unknown[:5])
            )
        existing = {row.syllabus_topic_id: row for row in planned.topics}
        wanted = list(dict.fromkeys(topic_ids))

        for topic_id, row in existing.items():
            if topic_id not in wanted:
                self.db.delete(row)
        for position, topic_id in enumerate(wanted):
            row = existing.get(topic_id)
            if row is None:
                self.db.add(PlannedClassTopic(
                    planned_class_id=planned.id,
                    syllabus_topic_id=topic_id,
                    position=position,
                    source=SOURCE_TEACHER,
                ))
            else:
                row.position = position
                # A teacher who keeps a topic in place has still reviewed it; the
                # source only changes when they move or add one, which is handled by
                # the branch above. Position changes alone do not rewrite provenance.
        self.db.commit()
        self.db.refresh(planned)
        return planned

    def move_topic(self, plan: TeachingPlan, topic_id: UUID, source_class_id: UUID,
                   target_class_id: UUID) -> None:
        """Move one topic from one class to another within the same plan."""
        if source_class_id == target_class_id:
            return
        source = self.get_class(source_class_id)
        target = self.get_class(target_class_id)
        if source.teaching_plan_id != plan.id or target.teaching_plan_id != plan.id:
            raise PlanConflict("Both classes must belong to the same teaching plan.")
        row = self.db.scalar(
            select(PlannedClassTopic).where(
                PlannedClassTopic.planned_class_id == source_class_id,
                PlannedClassTopic.syllabus_topic_id == topic_id,
            )
        )
        if row is None:
            raise PlanConflict("That topic is not allocated to the class it was moved from.")
        duplicate = self.db.scalar(
            select(PlannedClassTopic.id).where(
                PlannedClassTopic.planned_class_id == target_class_id,
                PlannedClassTopic.syllabus_topic_id == topic_id,
            )
        )
        if duplicate:
            # Already taught in the target class: moving it there means removing it
            # from the source rather than failing.
            self.db.delete(row)
        else:
            row.planned_class_id = target_class_id
            row.position = len(target.topics)
            row.source = SOURCE_TEACHER
        self.db.commit()

    def reschedule(self, plan: TeachingPlan, start: date | None,
                   holidays: set[date] | None = None) -> TeachingPlan:
        """Re-date the classes that have not happened yet.

        Classes already marked completed keep their dates: a plan shifted around a
        holiday must not rewrite history. Cancelled classes are skipped and take no
        slot.
        """
        course = plan.course
        holidays = holidays or set()
        rows = [row for row in self.classes(plan) if row.status != CLASS_CANCELLED]
        movable = [row for row in rows if row.status != CLASS_COMPLETED]
        if not movable:
            return plan

        begin = start or course.start_date
        dates = session_dates(
            begin, course.end_date, course.classes_per_week or 0, holidays, len(movable)
        )
        for row, day in zip(movable, dates, strict=True):
            row.scheduled_on = day

        basis = dict(plan.basis or {})
        basis["holidays"] = sorted(day.isoformat() for day in holidays)
        basis["rescheduled_from"] = begin.isoformat() if begin else None
        plan.basis = basis
        self.db.commit()
        self.db.refresh(plan)
        return plan
