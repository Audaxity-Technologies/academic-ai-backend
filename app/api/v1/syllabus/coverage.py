from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.database.dependencies.auth import get_current_user
from app.database.dependencies.database import get_db
from app.models.user import User
from app.schemas.syllabus_coverage import (
    AlignmentQueued, CourseProgress, LectureCoverage, LectureSummary,
    RealignmentQueued, TopicProgress,
)
from app.services.course_modules import course_modules
from app.services.course_service import CourseService
from app.services.material_access import authorize_note
from app.services.note_service import NoteService
from app.services.syllabus_alignment_service import (
    active_version, queue_course_realignment, run_lecture_alignment,
)
from app.services.syllabus_coverage_service import checked_version, course_progress, lecture_progress
from app.core.ai_allowance import spend_ai_allowance

router = APIRouter(tags=["Syllabus coverage"])


@router.get("/courses/{course_id}/syllabus/progress", response_model=CourseProgress)
def progress(course_id: UUID, version_id: UUID | None = None, legacy: bool = False,
             db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    CourseService(db).get_course_for_user(course_id, user)
    version = checked_version(db, course_id, version_id, legacy)
    return course_progress(db, course_id, version, user)


@router.get("/courses/{course_id}/syllabus/remaining", response_model=list[TopicProgress])
def remaining(course_id: UUID, version_id: UUID | None = None, legacy: bool = False,
              offset: int = Query(0, ge=0), limit: int | None = Query(None, ge=1, le=200),
              db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    report = progress(course_id, version_id, legacy, db, user)
    # Never taught first, then partly taught, then merely mentioned, then weak evidence.
    priority = {"not_covered": 0, "partially_covered": 1, "mentioned": 2}
    topics = sorted(
        (topic for unit in report["units"] for topic in unit["topics"]
         if topic["status"] in priority or topic["needs_review"]),
        key=lambda topic: priority.get(topic["status"], 3),
    )
    return topics[offset:offset + limit if limit is not None else None]


@router.post("/courses/{course_id}/syllabus/realign", dependencies=[Depends(spend_ai_allowance)], status_code=202,
             response_model=RealignmentQueued)
def realign(course_id: UUID, tasks: BackgroundTasks,
            db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Queue alignment of every transcribed lecture against the active syllabus version."""
    CourseService(db).get_course(course_id, user)
    if active_version(db, course_id) is None:
        raise HTTPException(409, "Confirm a syllabus version before realigning lectures.")
    lecture_ids = queue_course_realignment(db, course_id)
    for lecture_id in lecture_ids:
        tasks.add_task(run_lecture_alignment, lecture_id)
    return {"status": "pending", "queued_lectures": len(lecture_ids)}


@router.get("/lectures/{lecture_id}/syllabus-mapping", response_model=LectureCoverage)
def mapping(lecture_id: UUID, version_id: UUID | None = None, legacy: bool = False,
            offset: int = Query(0, ge=0), limit: int | None = Query(None, ge=1, le=200),
            db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    note = authorize_note(db, user, NoteService(db).get_lecture_note(lecture_id))
    result = lecture_progress(db, note.lecture, version_id, legacy)
    result["mappings"] = result["mappings"][offset:offset + limit if limit is not None else None]
    return result


@router.get("/lectures/{lecture_id}/syllabus-summary", response_model=LectureSummary)
def summary(lecture_id: UUID, version_id: UUID | None = None, legacy: bool = False,
            db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    note = authorize_note(db, user, NoteService(db).get_lecture_note(lecture_id))
    return lecture_progress(db, note.lecture, version_id, legacy)


@router.post("/lectures/{lecture_id}/syllabus-mapping/retry", dependencies=[Depends(spend_ai_allowance)], status_code=202,
             response_model=AlignmentQueued)
def retry(lecture_id: UUID, tasks: BackgroundTasks,
          db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    note = authorize_note(db, user, NoteService(db).get_lecture_note(lecture_id))
    lecture = note.lecture
    CourseService(db).get_course(lecture.course_id, user)
    if not lecture.transcript:
        raise HTTPException(409, "This lecture has no saved transcript.")
    try:
        db.refresh(lecture, with_for_update={"nowait": True})
    except OperationalError as exc:
        sqlstate = getattr(exc.orig, "sqlstate", None) or getattr(exc.orig, "pgcode", None)
        if sqlstate != "55P03":
            raise
        db.rollback()
        raise HTTPException(409, "Alignment is already running for this lecture.") from exc
    lecture.alignment_status = "pending"
    lecture.alignment_error = None
    db.commit()
    tasks.add_task(run_lecture_alignment, lecture.id)
    return {"status": "pending"}


@router.get("/courses/{course_id}/modules")
def modules(course_id: UUID, version_id: UUID | None = None, legacy: bool = False,
            db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """The course as its modules, and as its days.

    One endpoint for two readers. A student uses it to revise a module at a
    time, or to find the day they missed. A teacher uses `left_behind` on it:
    the topics skipped in a module they have already moved past, which is the
    only kind of gap the ordinary run of teaching will never close by itself.

    No response model: the shape is the coverage service's unit structure with
    classes and gaps attached, and pinning a schema over it would mean
    restating a tree that is already defined by `CourseProgress`.
    """
    CourseService(db).get_course_for_user(course_id, user)
    return course_modules(db, course_id, user, version_id, legacy)
