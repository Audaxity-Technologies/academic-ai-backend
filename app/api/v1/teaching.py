"""The teacher-facing teaching API: dashboard, plan, classes and class material.

Authorisation is the same rule everywhere in this module and is never reimplemented:
`CourseService.get_course` already refuses anyone who is not the owning teacher, so
every route resolves whatever it was given back to a course and calls it. A planned
class is reached through its plan, and a material through its class, so a teacher
cannot read or generate material for a course that is not theirs.

Generation and proposal are the two slow operations. Proposal runs inside the request
because a teacher is staring at it and it is a single model call. Material generation
returns 202 immediately and finishes in a background task, because a deck takes long
enough that holding the request open would hit the client's timeout — the failure the
audit of this codebase found in the lecture upload path, and not one worth repeating.
"""
import logging
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.core.features import require_feature
from app.core.constants import UserRole
from app.database.dependencies.auth import get_current_user
from app.database.dependencies.database import get_db
from app.models.lecture import Lecture
from app.models.syllabus import SyllabusTopic
from app.models.teaching_plan import (
    MATERIAL_KINDS,
    ClassMaterial,
    PlannedClass,
    TeachingPlan,
)
from app.models.user import User
from app.schemas.class_material import MaterialResponse
from app.schemas.teaching_plan import (
    AddClassRequest,
    LinkLectureRequest,
    MoveTopicRequest,
    PlannedClassResponse,
    ProposePlanRequest,
    ReschedulePlanRequest,
    SetClassTopicsRequest,
    TeachingPlanResponse,
    UpdateClassRequest,
)
from app.services.class_coverage_service import class_delivery
from app.services.stored_files import serve_stored_file
from app.services.class_material_service import (
    ClassMaterialService,
    MaterialConflict,
    run_material_generation,
)
from app.services.course_service import CourseService
from app.services.teaching_dashboard_service import (
    course_teaching_progress,
    teaching_overview,
)
from app.services.syllabus_alignment_service import active_version
from app.services.teaching_plan_service import PlanConflict, TeachingPlanService
from app.core.ai_allowance import spend_ai_allowance

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/teaching", tags=["Teaching"])

# Chosen by the file's own extension rather than by material kind, so a kind that
# later renders to a different format does not silently serve the wrong type and
# leave the browser trying to open a PDF as a presentation.
MEDIA_TYPES = {
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".pdf": "application/pdf",
}
FALLBACK_MEDIA_TYPE = "application/octet-stream"


def teacher_only(user: User) -> User:
    """The whole module is staff-facing. Students are refused before any lookup."""
    if user.role != UserRole.TEACHER:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only teachers can use the teaching planner.",
        )
    return user


def owned_course(db: Session, user: User, course_id: UUID):
    teacher_only(user)
    return CourseService(db).get_course(course_id, user)


def owned_class(db: Session, user: User, planned_class_id: UUID) -> PlannedClass:
    """Resolve a planned class and prove the caller owns the course behind it."""
    teacher_only(user)
    planned = db.get(PlannedClass, planned_class_id)
    if planned is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Planned class not found."
        )
    plan = db.get(TeachingPlan, planned.teaching_plan_id)
    CourseService(db).get_course(plan.course_id, user)
    return planned


def plan_payload(db: Session, plan: TeachingPlan) -> dict:
    service = TeachingPlanService(db)
    classes = service.classes(plan)
    dated = [row.scheduled_on for row in classes if row.scheduled_on]
    return {
        **{field: getattr(plan, field) for field in (
            "id", "course_id", "syllabus_document_id", "version", "status", "source",
            "approved_at", "created_at", "updated_at",
        )},
        "assumptions": plan.assumptions or [],
        "basis": plan.basis or {},
        "total_classes": len(classes),
        "lecture_classes": sum(1 for row in classes if row.kind == "lecture"),
        "scheduled_through": max(dated) if dated else None,
        "classes": [class_payload(row) for row in classes],
    }


def class_payload(planned: PlannedClass) -> dict:
    return {
        **{field: getattr(planned, field) for field in (
            "id", "sequence", "title", "kind", "status", "scheduled_on",
            "duration_minutes", "teaching_notes", "completed_at",
        )},
        "objectives": planned.objectives or [],
        "topics": [{
            "syllabus_topic_id": link.syllabus_topic_id,
            "title": link.syllabus_topic.title if link.syllabus_topic else "",
            "number": link.syllabus_topic.number if link.syllabus_topic else None,
            "unit_id": link.syllabus_topic.syllabus_unit_id if link.syllabus_topic else None,
            "position": link.position,
            "allocated_minutes": link.allocated_minutes,
            "source": link.source,
        } for link in planned.topics],
    }


# ---- dashboard ---------------------------------------------------------------


@router.get("/overview")
def overview(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Every course this teacher owns, with what is waiting on them in each."""
    teacher_only(user)
    return teaching_overview(db, user)


@router.get("/courses/{course_id}/progress")
def progress(course_id: UUID, db: Session = Depends(get_db),
             user: User = Depends(get_current_user)):
    """Schedule progress and syllabus coverage for one course, reported separately."""
    course = owned_course(db, user, course_id)
    return course_teaching_progress(db, course)


# ---- the plan ----------------------------------------------------------------


@router.get("/courses/{course_id}/plan", response_model=TeachingPlanResponse)
def get_plan(course_id: UUID, plan_id: UUID | None = None,
             db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    owned_course(db, user, course_id)
    plan = TeachingPlanService(db).get_plan(course_id, plan_id)
    return plan_payload(db, plan)


@router.get("/courses/{course_id}/plannable-topics")
def plannable_topics(course_id: UUID, db: Session = Depends(get_db),
                     user: User = Depends(get_current_user)):
    """The syllabus topics a class can be allocated, for the editor.

    These come from the syllabus version the current plan was built from (the
    confirmed version when there is no plan). `active_syllabus_document_id` is the
    course's confirmed version now, so the editor can say when a plan follows an
    earlier one. Only top-level topics are listed, because only they are
    scheduled; each carries its subtopic count so the teacher can see how much
    sits under it.
    """
    course = owned_course(db, user, course_id)
    service = TeachingPlanService(db)
    try:
        version, topics, units = service.editable_topics(course)
    except PlanConflict as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    unit_titles = {unit.id: unit.title for unit in units}
    children: dict = {}
    for topic in topics:
        if topic.parent_id:
            children[topic.parent_id] = children.get(topic.parent_id, 0) + 1
    return {
        "syllabus_document_id": version,
        "active_syllabus_document_id": active_version(db, course.id),
        "topics": [{
            "id": topic.id,
            "title": topic.title,
            "number": topic.number,
            "unit_id": topic.syllabus_unit_id,
            "unit_title": unit_titles.get(topic.syllabus_unit_id, "Syllabus topics"),
            "subtopics": children.get(topic.id, 0),
            "official_hours": topic.official_hours,
        } for topic in topics if topic.parent_id is None],
    }


@router.post("/courses/{course_id}/plan/propose", dependencies=[Depends(spend_ai_allowance)], response_model=TeachingPlanResponse,
             status_code=status.HTTP_201_CREATED)
def propose(course_id: UUID, request: ProposePlanRequest,
            db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Propose a class-by-class plan. Always a draft: approval is a separate act."""
    course = owned_course(db, user, course_id)
    try:
        plan = TeachingPlanService(db).propose(
            course, holidays=set(request.holidays), use_model=request.use_model
        )
    except PlanConflict as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    except Exception as exc:
        logger.exception("Plan proposal failed for course %s", course_id)
        db.rollback()
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            "Could not build a teaching plan. Retry, or propose without the model.",
        ) from exc
    return plan_payload(db, plan)


@router.post("/courses/{course_id}/plan/approve", response_model=TeachingPlanResponse)
def approve(course_id: UUID, plan_id: UUID | None = None,
            db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    owned_course(db, user, course_id)
    service = TeachingPlanService(db)
    plan = service.get_plan(course_id, plan_id)
    try:
        plan = service.approve(plan, user)
    except PlanConflict as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return plan_payload(db, plan)


@router.post("/courses/{course_id}/plan/reschedule", response_model=TeachingPlanResponse)
def reschedule(course_id: UUID, request: ReschedulePlanRequest,
               plan_id: UUID | None = None, db: Session = Depends(get_db),
               user: User = Depends(get_current_user)):
    """Re-date the classes that have not happened yet, skipping holidays."""
    owned_course(db, user, course_id)
    service = TeachingPlanService(db)
    plan = service.get_plan(course_id, plan_id)
    plan = service.reschedule(plan, request.start_date, set(request.holidays))
    return plan_payload(db, plan)


@router.post("/courses/{course_id}/plan/classes", response_model=PlannedClassResponse,
             status_code=status.HTTP_201_CREATED)
def add_class(course_id: UUID, request: AddClassRequest, plan_id: UUID | None = None,
              db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    owned_course(db, user, course_id)
    service = TeachingPlanService(db)
    plan = service.get_plan(course_id, plan_id)
    try:
        planned = service.add_class(
            plan, title=request.title, kind=request.kind,
            after_sequence=request.after_sequence,
            duration_minutes=request.duration_minutes,
            scheduled_on=request.scheduled_on, objectives=request.objectives,
        )
    except PlanConflict as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return class_payload(planned)


@router.post("/courses/{course_id}/plan/topics/move", status_code=status.HTTP_204_NO_CONTENT)
def move_topic(course_id: UUID, request: MoveTopicRequest, plan_id: UUID | None = None,
               db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Move one topic between two classes of the same plan."""
    owned_course(db, user, course_id)
    service = TeachingPlanService(db)
    plan = service.get_plan(course_id, plan_id)
    try:
        service.move_topic(plan, request.topic_id, request.from_class_id,
                           request.to_class_id)
    except PlanConflict as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc


# ---- one class ---------------------------------------------------------------


@router.get("/classes/{planned_class_id}")
def class_workspace(planned_class_id: UUID, db: Session = Depends(get_db),
                    user: User = Depends(get_current_user)):
    """Everything the class workspace shows, in one request.

    Includes the neighbouring classes so the workspace can offer a recap of the last
    session and a preview of the next without two more round trips.
    """
    planned = owned_class(db, user, planned_class_id)
    service = TeachingPlanService(db)
    materials = ClassMaterialService(db)
    # Opening the workspace is also when a generation lost to a restart is turned
    # into a retryable failure, so a teacher never sees a permanent spinner.
    materials.reclaim_stalled(planned.id)

    plan = db.get(TeachingPlan, planned.teaching_plan_id)
    siblings = service.classes(plan)
    by_sequence = {row.sequence: row for row in siblings}
    previous = by_sequence.get(planned.sequence - 1)
    following = by_sequence.get(planned.sequence + 1)

    detailed = next((row for row in siblings if row.id == planned.id), planned)
    subtopics = []
    topic_ids = [link.syllabus_topic_id for link in detailed.topics]
    if topic_ids:
        subtopics = [{
            "id": row.id, "title": row.title, "parent_id": row.parent_id,
            "number": row.number,
        } for row in db.scalars(
            select(SyllabusTopic)
            .where(SyllabusTopic.parent_id.in_(topic_ids))
            .order_by(SyllabusTopic.position)
        )]

    lectures = list(db.scalars(
        select(Lecture)
        .where(Lecture.planned_class_id == planned.id)
        .options(joinedload(Lecture.note))
        .order_by(Lecture.created_at)
    ).unique())

    return {
        "plan": {"id": plan.id, "status": plan.status, "course_id": plan.course_id,
                 "total_classes": len(siblings)},
        "class": class_payload(detailed),
        "subtopics": subtopics,
        "previous_class": {
            "id": previous.id, "sequence": previous.sequence, "title": previous.title,
            "status": previous.status,
        } if previous else None,
        "next_class": {
            "id": following.id, "sequence": following.sequence,
            "title": following.title, "topics": [
                link.syllabus_topic.title for link in following.topics
                if link.syllabus_topic
            ],
        } if following else None,
        "materials": materials.summaries(planned.id),
        "lectures": [{
            "lecture_id": item.id, "title": item.title, "status": item.status,
            "processing_error": item.processing_error,
            "alignment_status": item.alignment_status,
            "note_id": item.note.id if item.note else None,
            "note_status": item.note.status if item.note else None,
            "created_at": item.created_at,
        } for item in lectures],
    }


@router.patch("/classes/{planned_class_id}", response_model=PlannedClassResponse)
def update_class(planned_class_id: UUID, request: UpdateClassRequest,
                 db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    planned = owned_class(db, user, planned_class_id)
    try:
        planned = TeachingPlanService(db).update_class(planned, request)
    except PlanConflict as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    return class_payload(TeachingPlanService(db).get_class(planned.id))


@router.delete("/classes/{planned_class_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_class(planned_class_id: UUID, db: Session = Depends(get_db),
                 user: User = Depends(get_current_user)):
    planned = owned_class(db, user, planned_class_id)
    TeachingPlanService(db).delete_class(planned)


@router.put("/classes/{planned_class_id}/topics", response_model=PlannedClassResponse)
def set_topics(planned_class_id: UUID, request: SetClassTopicsRequest,
               db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    planned = owned_class(db, user, planned_class_id)
    service = TeachingPlanService(db)
    try:
        service.set_class_topics(planned, request.topic_ids)
    except PlanConflict as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return class_payload(service.get_class(planned.id))


@router.get("/classes/{planned_class_id}/delivery")
def delivery(planned_class_id: UUID, db: Session = Depends(get_db),
             user: User = Depends(get_current_user)):
    """What this class planned to teach against what its lecture evidences."""
    planned = owned_class(db, user, planned_class_id)
    return class_delivery(db, planned)


# ---- material ----------------------------------------------------------------


@router.get("/classes/{planned_class_id}/materials", dependencies=[Depends(require_feature("class_materials"))])
def list_materials(planned_class_id: UUID, db: Session = Depends(get_db),
                   user: User = Depends(get_current_user)):
    planned = owned_class(db, user, planned_class_id)
    service = ClassMaterialService(db)
    service.reclaim_stalled(planned.id)
    return {"materials": service.summaries(planned.id)}


@router.get("/classes/{planned_class_id}/materials/{kind}", dependencies=[Depends(require_feature("class_materials"))],
            response_model=MaterialResponse)
def get_material(planned_class_id: UUID, kind: str, db: Session = Depends(get_db),
                 user: User = Depends(get_current_user)):
    planned = owned_class(db, user, planned_class_id)
    if kind not in MATERIAL_KINDS:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown material kind.")
    material = ClassMaterialService(db).get_material(planned.id, kind)
    if material is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            f"No {kind} has been generated for this class yet.",
        )
    return {
        **{field: getattr(material, field) for field in (
            "id", "planned_class_id", "kind", "status", "error", "model", "provider",
            "prompt_version", "generated_at", "created_at", "updated_at", "content",
        )},
        "has_file": bool(material.file_path),
    }


@router.post("/classes/{planned_class_id}/materials/{kind}", dependencies=[Depends(spend_ai_allowance), Depends(require_feature("class_materials"))],
             status_code=status.HTTP_202_ACCEPTED)
def generate(planned_class_id: UUID, kind: str, tasks: BackgroundTasks,
             db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Queue generation of one material and return immediately.

    202 with a status to poll, rather than holding the request open for the two
    minutes a deck can take.
    """
    planned = owned_class(db, user, planned_class_id)
    service = ClassMaterialService(db)
    try:
        material, attempt = service.claim(planned, kind)
    except MaterialConflict as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    tasks.add_task(run_material_generation, material.id, attempt)
    return {"material_id": material.id, "kind": kind, "status": material.status}


@router.get("/materials/{material_id}/download", dependencies=[Depends(require_feature("class_materials"))])
def download_material(material_id: UUID, db: Session = Depends(get_db),
                      user: User = Depends(get_current_user)):
    """Download a generated file. Only the .pptx has one today."""
    teacher_only(user)
    service = ClassMaterialService(db)
    material = db.get(ClassMaterial, material_id)
    if material is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Material not found.")
    owned_class(db, user, material.planned_class_id)
    try:
        stored = service.stored_file(material)
    except MaterialConflict as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc

    planned = db.get(PlannedClass, material.planned_class_id)
    suffix = Path(stored).suffix.lower()
    name = f"class-{planned.sequence}-{material.kind}{suffix}"
    return serve_stored_file(
        stored, filename=name,
        media_type=MEDIA_TYPES.get(suffix, FALLBACK_MEDIA_TYPE),
        missing="The generated file is no longer available. Retry it.",
    )


# ---- linking a lecture to a class --------------------------------------------


@router.post("/lectures/{lecture_id}/planned-class", status_code=status.HTTP_200_OK)
def link_lecture(lecture_id: UUID, request: LinkLectureRequest,
                 db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Attach an existing lecture to a planned class, or detach it.

    Exists so a lecture recorded outside the plan, or against the wrong session, can
    be put where it belongs without re-recording or reprocessing anything.
    """
    teacher_only(user)
    lecture = db.get(Lecture, lecture_id)
    if lecture is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Lecture not found.")
    CourseService(db).get_course(lecture.course_id, user)

    if request.planned_class_id is None:
        lecture.planned_class_id = None
    else:
        planned = owned_class(db, user, request.planned_class_id)
        plan = db.get(TeachingPlan, planned.teaching_plan_id)
        if plan.course_id != lecture.course_id:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "That planned class belongs to a different course.",
            )
        lecture.planned_class_id = planned.id
    db.commit()
    return {"lecture_id": lecture.id, "planned_class_id": lecture.planned_class_id}
