
import hashlib
from pathlib import Path
import uuid
from uuid import UUID, uuid4
from datetime import datetime
import re

from pydantic import BaseModel, Field
from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, UploadFile, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.dependencies.database import get_db
from app.services.lecture_service import LectureService
from app.core.constants import (
    UNTITLED_LECTURE,
    LectureSourceType,
    LectureStatus,
)
from app.database.dependencies.auth import get_current_user
from app.models.user import User
from app.schemas.lecture import LectureProgress, LectureResponse
from app.models.course import Course
from app.services.course_service import CourseService
from app.services.storage import course_key, get_storage
from app.services.stored_files import received_upload, stored_file_available
from app.services.material_access import authorize_note
from app.services.note_service import NoteService
from app.services.job_queue import enqueue_lecture
from app.services.recording_consent_service import RecordingConsentService
from app.services.lecture_processing import reclaim_if_orphaned
from app.services.lecture_submissions import fingerprint, hold, reject_saved_transcript, release
from app.core.constants import UserRole, NoteStatus
from app.models.lecture import Lecture
from app.models.note import Note
from app.models.teaching_plan import PlannedClass, TeachingPlan
from app.core.ai_allowance import spend_ai_allowance


router = APIRouter(
    prefix="/lectures",
    tags=["Lectures"],
)

DEBUG_DIR = Path("debug_outputs")
DEBUG_DIR.mkdir(exist_ok=True)

# What a submitting request answers: the lecture exists, its notes are on the way.
QUEUED_MESSAGE = (
    "The lecture is saved and its notes are being made. This takes a few minutes; "
    "you can leave the page."
)


def _queued(lecture, linked_class) -> dict:
    return {
        "lecture_id": str(lecture.id),
        "planned_class_id": str(linked_class) if linked_class else None,
        "status": "processing",
        "message": QUEUED_MESSAGE,
    }


def checked_planned_class(db, course_id, planned_class_id):
    """Confirm a planned class belongs to this course before linking a lecture to it.

    The foreign key alone would allow a lecture to be attached to another course's
    plan, which would then report that course's syllabus as taught. Ownership of the
    course itself is already established by the caller.
    """
    if planned_class_id is None:
        return None
    planned = db.get(PlannedClass, planned_class_id)
    if planned is None:
        raise HTTPException(status_code=404, detail="Planned class not found")
    plan = db.get(TeachingPlan, planned.teaching_plan_id)
    if plan is None or plan.course_id != course_id:
        raise HTTPException(
            status_code=409,
            detail="That planned class belongs to a different course",
        )
    return planned.id


class TranscriptRequest(BaseModel):
    course_id: UUID
    transcript: str = Field(min_length=1, max_length=2_000_000)
    filename: str = Field(default="transcript", max_length=255)
    title: str | None = Field(default=None, max_length=255)
    # Which planned class this lecture delivers, when it was submitted from one.
    # Optional: submitting a lecture outside any plan behaves exactly as before.
    planned_class_id: UUID | None = None


@router.post("/upload", dependencies=[Depends(spend_ai_allowance)], status_code=202)
def upload_lecture(
    background_tasks: BackgroundTasks,
    course_id: UUID = Form(...),
    title: str | None = Form(None, max_length=255),
    planned_class_id: UUID | None = Form(None),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Save a recording as a lecture and make its notes in the background.

    Answers 202 as soon as the file is stored and the lecture exists; transcription,
    notes and syllabus alignment follow (`lecture_processing.process`). Poll
    `GET /lectures/{id}` for the outcome.
    """
    original_filename = Path(file.filename or "lecture_audio").name
    extension = Path(original_filename).suffix.lower() or ".webm"
    CourseService(db).get_course(course_id, current_user)
    linked_class = checked_planned_class(db, course_id, planned_class_id)
    if extension not in {".wav", ".mp3", ".m4a", ".ogg", ".webm", ".mp4", ".flac"}:
        file.file.close()
        raise HTTPException(status_code=422, detail="Choose a supported audio file")
    # Before a single byte is stored: a class that has not been told it is
    # recorded does not get recorded. After the file check, so that a wrong file
    # is named as a wrong file rather than answered with a consent error.
    RecordingConsentService(db).require_notice(course_id)
    claim_key = None
    stored_key = None
    course = db.get(Course, course_id)
    # The recording lands on a temporary file first, so the size limit is enforced as
    # the bytes arrive, and only a complete upload reaches the store.
    with received_upload(file, max_bytes=250 * 1024 * 1024, suffix=extension,
                         too_large="Audio must be smaller than 250 MB") as (
            temporary, size, digest):
        try:
            if size == 0:
                raise HTTPException(status_code=422, detail="The audio file is empty")
            # The same recording uploaded again while it is still being processed
            # (a double click) is refused rather than processed twice.
            claim_key = hold(course_id, digest)

            stored_key = course_key(getattr(course, "institution_id", None), course_id,
                                    "recordings", f"{uuid.uuid4().hex}{extension}")
            get_storage().put(stored_key, temporary)

            lecture = LectureService(db).create_lecture(
                course_id=course_id,
                title=title or UNTITLED_LECTURE,
                source_type=LectureSourceType.AUDIO,
                source_path=stored_key,
                planned_class_id=linked_class,
            )
            db.commit()
        except Exception:
            db.rollback()
            if claim_key is not None:
                release(claim_key)
            # Refused or failed before the lecture was saved: nothing refers to the
            # object, so it would otherwise sit in the bucket forever.
            if stored_key is not None:
                get_storage().delete(stored_key)
            raise

    enqueue_lecture(background_tasks, lecture.id, claim_key)
    return _queued(lecture, linked_class)


@router.post("/transcript", dependencies=[Depends(spend_ai_allowance)], status_code=202)
def process_transcript(
    request: TranscriptRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Save a pasted transcript as a lecture and make its notes in the background.

    Answers 202 once the transcript is stored; the notes and syllabus alignment
    follow. Poll `GET /lectures/{id}` for the outcome.
    """
    CourseService(db).get_course(request.course_id, current_user)
    linked_class = checked_planned_class(db, request.course_id, request.planned_class_id)
    if not request.transcript.strip():
        raise HTTPException(status_code=422, detail="Transcript cannot be blank")
    # A pasted transcript is a recording of the same class by another route, so
    # the same gate applies — after the content check, so an empty paste is
    # named as an empty paste.
    RecordingConsentService(db).require_notice(request.course_id)
    # A double click or a second submission must not create a second copy of the
    # same lecture: the saved transcript is checked, and the content is claimed
    # until its notes are made.
    reject_saved_transcript(db, request.course_id, request.transcript)
    claim_key = hold(request.course_id, fingerprint(request.transcript))

    safe_filename = re.sub(r"[^a-zA-Z0-9._-]", "_", Path(request.filename).stem)[:120] or "transcript"
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid4().hex
    session_dir = DEBUG_DIR / f"{safe_filename}_{timestamp}"
    lecture_service = LectureService(db)
    try:
        session_dir.mkdir(parents=True, exist_ok=True)
        transcript_path = session_dir / "01_full_transcript.txt"
        transcript_path.write_text(request.transcript, encoding="utf-8")

        lecture = lecture_service.create_lecture(
            course_id=request.course_id,
            title=request.title or UNTITLED_LECTURE,
            source_type=LectureSourceType.TRANSCRIPT,
            planned_class_id=linked_class,
        )
        lecture.debug_path = str(session_dir)
        lecture_service.save_transcript(
            lecture=lecture,
            content=request.transcript,
            language=None,
            transcript_path=str(transcript_path),
        )
        db.commit()
    except Exception:
        db.rollback()
        release(claim_key)
        raise

    enqueue_lecture(background_tasks, lecture.id, claim_key)
    return _queued(lecture, linked_class)


@router.get("/{lecture_id}", response_model=LectureProgress)
def lecture_progress(
    lecture_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Where a submitted lecture's processing stands, for its teacher.

    `status` is processing, completed or failed; a failure carries
    `processing_error`, a sentence for the teacher. `note_id` is set once the notes
    exist.
    """
    lecture = db.get(Lecture, lecture_id)
    if lecture is None:
        raise HTTPException(status_code=404, detail="Lecture not found")
    CourseService(db).get_course(lecture.course_id, current_user)
    reclaim_if_orphaned(db, lecture)
    note_id = db.scalar(select(Note.id).where(Note.lecture_id == lecture.id))
    return LectureProgress.model_validate(lecture).model_copy(update={"note_id": note_id})


RETRY_ONLY_FAILED = "Only a lecture whose notes failed can be tried again."
RECORDING_GONE = (
    "The recording for this lecture is no longer stored. Record or upload it again."
)
TRANSCRIPT_GONE = (
    "The transcript for this lecture is no longer stored. Submit it again."
)


@router.post("/{lecture_id}/retry", dependencies=[Depends(spend_ai_allowance)], status_code=202)
def retry_lecture(
    lecture_id: UUID,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Make the notes for a failed lecture again, from what was already submitted.

    The recording or transcript is kept when processing fails (an AI outage, a
    restart), so the teacher should not have to find the file and upload it again.
    Answers 202 like a submission; poll `GET /lectures/{id}` for the outcome.
    """
    lecture = db.get(Lecture, lecture_id)
    if lecture is None:
        raise HTTPException(status_code=404, detail="Lecture not found")
    CourseService(db).get_course(lecture.course_id, current_user)
    reclaim_if_orphaned(db, lecture)
    if lecture.status != LectureStatus.FAILED:
        raise HTTPException(status_code=409, detail=RETRY_ONLY_FAILED)
    if lecture.source_type == LectureSourceType.AUDIO:
        if not lecture.source_path or not stored_file_available(lecture.source_path):
            raise HTTPException(status_code=409, detail=RECORDING_GONE)
    elif lecture.transcript is None:
        raise HTTPException(status_code=409, detail=TRANSCRIPT_GONE)

    # Two clicks on Try again must not start two runs.
    claim_key = hold(lecture.course_id, f"retry:{lecture.id}")
    try:
        lecture.status = LectureStatus.PROCESSING
        lecture.processing_error = None
        db.commit()
    except Exception:
        db.rollback()
        release(claim_key)
        raise
    enqueue_lecture(background_tasks, lecture.id, claim_key)
    return _queued(lecture, lecture.planned_class_id)


NOTHING_TO_REMAKE = (
    "This lecture has no transcript stored, so its notes cannot be made again."
)
STILL_RUNNING = "This lecture is still being processed. Wait for it to finish."
ALREADY_APPROVED = (
    "These notes are approved and students are reading them. Move them back to draft "
    "first if you want them made again."
)


@router.post("/{lecture_id}/notes/regenerate", dependencies=[Depends(spend_ai_allowance)], status_code=202)
def regenerate_notes(
    lecture_id: UUID,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Write this lecture's notes again from the transcript already stored.

    `retry` exists for a lecture that failed. This is for one that succeeded and
    produced notes the teacher does not want to publish — the note generator was
    improved, or the first pass read the class badly. The recording is not touched
    and the transcript is not made again, so this costs one model call rather than
    a re-transcription, and the teacher's own transcript edits survive it.

    Approved notes are never replaced: approval is the teacher's signature and
    students read from it. Unapprove first.
    """
    lecture = db.get(Lecture, lecture_id)
    if lecture is None:
        raise HTTPException(status_code=404, detail="Lecture not found")
    CourseService(db).get_course(lecture.course_id, current_user)
    reclaim_if_orphaned(db, lecture)

    if lecture.status == LectureStatus.PROCESSING:
        raise HTTPException(status_code=409, detail=STILL_RUNNING)
    if lecture.transcript is None:
        raise HTTPException(status_code=409, detail=NOTHING_TO_REMAKE)

    note = db.scalar(select(Note).where(Note.lecture_id == lecture_id))
    if note is not None and note.status == NoteStatus.APPROVED:
        raise HTTPException(status_code=409, detail=ALREADY_APPROVED)

    # The same guard the retry path uses: two clicks must not start two runs.
    claim_key = hold(lecture.course_id, f"regenerate:{lecture.id}")
    try:
        lecture.status = LectureStatus.PROCESSING
        lecture.processing_error = None
        db.commit()
    except Exception:
        db.rollback()
        release(claim_key)
        raise
    enqueue_lecture(background_tasks, lecture.id, claim_key)
    return _queued(lecture, lecture.planned_class_id)


@router.get("/", response_model=list[LectureResponse])
def list_lectures(
    course_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    CourseService(db).get_course_for_user(course_id, current_user)
    lectures = LectureService(db).get_course_lectures(course_id)
    if current_user.role == UserRole.TEACHER:
        for lecture in lectures:
            reclaim_if_orphaned(db, lecture)
    return [lecture for lecture in lectures if current_user.role == UserRole.TEACHER
            or (lecture.note and lecture.note.status == NoteStatus.APPROVED)]


@router.get("/{lecture_id}/transcript")
def get_transcript(
    lecture_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    note = authorize_note(db, current_user, NoteService(db).get_lecture_note(lecture_id))
    transcript = note.lecture.transcript
    if transcript is None:
        raise HTTPException(status_code=404, detail="Transcript not found")
    return {"lecture_id": lecture_id, "content": transcript.content, "language": transcript.language}
