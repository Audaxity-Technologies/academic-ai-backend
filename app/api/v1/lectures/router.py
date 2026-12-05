
from contextlib import ExitStack
import hashlib
from pathlib import Path
import uuid
from uuid import UUID, uuid4
from datetime import datetime
import json
import re

from pydantic import BaseModel, Field
from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, UploadFile, HTTPException
from sqlalchemy.orm import Session

from app.database.dependencies.database import get_db
from app.services.lecture_service import LectureService
from app.core.constants import LectureSourceType, LectureStatus
from app.database.dependencies.auth import get_current_user
from app.models.user import User
from app.schemas.lecture import LectureResponse
from app.services.course_service import CourseService
from app.services.material_access import authorize_note
from app.services.note_service import NoteService
from app.services.lecture_submissions import claim, fingerprint, reject_saved_transcript
from app.core.constants import UserRole, NoteStatus

from app.ai.pipeline.lecture_pipeline import process_lecture
from app.ai.llm.notes import generate_notes_from_transcript
from app.ai.pipeline.chunking import chunk_transcript
from app.ai.export.pdf_generator import generate_pdf
from app.ai.export.html_renderer import render_html
from app.services.syllabus_alignment_service import run_lecture_alignment
from app.models.teaching_plan import PlannedClass, TeachingPlan


router = APIRouter(
    prefix="/lectures",
    tags=["Lectures"],
)

UPLOAD_DIR = Path("uploads")
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

OUTPUT_DIR = Path("outputs")
OUTPUT_DIR.mkdir(exist_ok=True)

DEBUG_DIR = Path("debug_outputs")
DEBUG_DIR.mkdir(exist_ok=True)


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


@router.post("/upload")
def upload_lecture(
    background_tasks: BackgroundTasks,
    course_id: UUID = Form(...),
    title: str | None = Form(None, max_length=255),
    planned_class_id: UUID | None = Form(None),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Audio upload pipeline:
    1. Save audio
    2. Create lecture
    3. Transcribe audio and generate notes
    4. Save transcript and notes
    5. Map notes against course syllabus
    6. Save mapping results and complete lecture
    """
    original_filename = Path(file.filename or "lecture_audio").name
    extension = Path(original_filename).suffix.lower() or ".webm"
    CourseService(db).get_course(course_id, current_user)
    linked_class = checked_planned_class(db, course_id, planned_class_id)
    safe_filename = Path(file.filename or "lecture_audio").name
    if Path(safe_filename).suffix.lower() not in {".wav", ".mp3", ".m4a", ".ogg", ".webm", ".mp4", ".flac"}:
        file.file.close()
        raise HTTPException(status_code=422, detail="Choose a supported audio file")
    suffix = Path(safe_filename).suffix.lower()
    stem = re.sub(r"[^a-zA-Z0-9._-]", "_", Path(safe_filename).stem)[:120] or "lecture"
    safe_filename = f"{uuid4().hex}_{stem}{suffix}"
    file_path = UPLOAD_DIR / safe_filename

    unique_filename = f"{uuid.uuid4().hex}{extension}"
    file_path = UPLOAD_DIR / unique_filename
    lecture_service = LectureService(db)
    lecture = None
    guard = ExitStack()
    digest = hashlib.sha256()

    try:
        size = 0
        with file_path.open("wb") as buffer:
            while chunk := file.file.read(1024 * 1024):
                size += len(chunk)
                digest.update(chunk)
                if size > 250 * 1024 * 1024:
                    raise HTTPException(status_code=413, detail="Audio must be smaller than 250 MB")
                buffer.write(chunk)
        if size == 0:
            raise HTTPException(status_code=422, detail="The audio file is empty")
        # The same recording uploaded twice at once (double click) is processed once.
        guard.enter_context(claim(course_id, digest.hexdigest()))

        lecture_title = title or Path(safe_filename).stem

        lecture = lecture_service.create_lecture(
            course_id=course_id,
            title=lecture_title,
            source_type=LectureSourceType.AUDIO,
            source_path=str(file_path),
            planned_class_id=linked_class,
        )

        result = process_lecture(str(file_path))

        lecture_service.save_transcript(
            lecture=lecture,
            content=result["transcript"],
            language=result.get("language"),
            segments=result.get("segments"),
            transcript_path=str(
                DEBUG_DIR
                / Path(result["debug_folder"]).name
                / "01_full_transcript.txt"
            ),
        )

        lecture_service.save_note(
            lecture=lecture,
            title=result["notes"].get("title", lecture_title),
            content=result["notes"],
            pdf_path=result["pdf"],
            html_path=result["html"],
        )

        lecture.debug_path = result["debug_folder"]
        lecture.alignment_status = "pending"
        lecture_service.mark_completed(lecture)

        db.commit()
        background_tasks.add_task(run_lecture_alignment, lecture.id)

        return {
            "lecture_id": str(lecture.id),
            "planned_class_id": str(linked_class) if linked_class else None,
            "status": "completed",
            "transcript": result["transcript"],
            "notes": result["notes"],
            "pdf": result["pdf"],
            "html": result["html"],
            "syllabus_mapping": {
                "status": "pending", "mappings": [], "coverage_percentage": 0.0,
                "message": "Syllabus alignment is queued.",
            },
        }

    except Exception:
        db.rollback()

        if lecture is not None:
            try:
                lecture_service.mark_failed(lecture)
                db.commit()
            except Exception:
                db.rollback()
        else:
            # Refused before a lecture existed (empty, too large, duplicate): the
            # file written by this request is not referenced by anything.
            file_path.unlink(missing_ok=True)

        raise

    finally:
        guard.close()
        file.file.close()


@router.post("/transcript")
def process_transcript(
    request: TranscriptRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Direct transcript pipeline:
    1. Save transcript and generate notes
    2. Generate PDF and HTML
    3. Save lecture, transcript and notes
    4. Map notes against the course syllabus
    5. Persist mapping results
    """
    CourseService(db).get_course(request.course_id, current_user)
    linked_class = checked_planned_class(db, request.course_id, request.planned_class_id)
    if not request.transcript.strip():
        raise HTTPException(status_code=422, detail="Transcript cannot be blank")
    # A double click or a retry after a client timeout must not create a second
    # copy of the same lecture.
    reject_saved_transcript(db, request.course_id, request.transcript)
    with claim(request.course_id, fingerprint(request.transcript)):
        return _generate_transcript_lecture(request, background_tasks, db, linked_class)


def _generate_transcript_lecture(request, background_tasks, db, linked_class):
    safe_filename = re.sub(r"[^a-zA-Z0-9._-]", "_", Path(request.filename).stem)[:120] or "transcript"
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid4().hex

    session_dir = DEBUG_DIR / f"{safe_filename}_{timestamp}"
    session_dir.mkdir(parents=True, exist_ok=True)

    transcript = request.transcript
    transcript_path = session_dir / "01_full_transcript.txt"

    lecture_service = LectureService(db)
    lecture = None

    try:
        transcript_path.write_text(
            transcript,
            encoding="utf-8",
        )

        chunks = chunk_transcript(transcript)

        (session_dir / "02_chunks.json").write_text(
            json.dumps(chunks, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        final_notes = generate_notes_from_transcript(
            transcript,
            chunks,
        )

        (session_dir / "04_final_notes.json").write_text(
            json.dumps(final_notes, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        pdf_path = OUTPUT_DIR / f"{safe_filename}_{timestamp}_notes.pdf"
        html_path = OUTPUT_DIR / f"{safe_filename}_{timestamp}_notes.html"

        generate_pdf(final_notes, str(pdf_path))
        render_html(final_notes, str(html_path))

        lecture_title = request.title or safe_filename

        lecture = lecture_service.create_lecture(
            course_id=request.course_id,
            title=lecture_title,
            source_type=LectureSourceType.TRANSCRIPT,
            planned_class_id=linked_class,
        )

        lecture_service.save_transcript(
            lecture=lecture,
            content=transcript,
            language=None,
            transcript_path=str(transcript_path),
        )

        lecture_service.save_note(
            lecture=lecture,
            title=final_notes.get("title", lecture_title),
            content=final_notes,
            pdf_path=str(pdf_path),
            html_path=str(html_path),
        )

        lecture.debug_path = str(session_dir)
        lecture.alignment_status = "pending"
        lecture_service.mark_completed(lecture)

        db.commit()
        background_tasks.add_task(run_lecture_alignment, lecture.id)

        return {
            "lecture_id": str(lecture.id),
            "planned_class_id": str(linked_class) if linked_class else None,
            "status": "completed",
            "transcript_length": len(transcript),
            "chunks": len(chunks),
            "notes": final_notes,
            "pdf": str(pdf_path),
            "html": str(html_path),
            "debug_folder": str(session_dir),
            "syllabus_mapping": {
                "status": "pending", "mappings": [], "coverage_percentage": 0.0,
                "message": "Syllabus alignment is queued.",
            },
        }

    except Exception:
        db.rollback()

        if lecture is not None:
            try:
                lecture_service.mark_failed(lecture)
                db.commit()
            except Exception:
                db.rollback()

        raise


@router.get("/", response_model=list[LectureResponse])
def list_lectures(
    course_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    CourseService(db).get_course_for_user(course_id, current_user)
    lectures = LectureService(db).get_course_lectures(course_id)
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
