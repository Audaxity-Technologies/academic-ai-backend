"""Turning a submitted lecture into notes, in the background.

Notes take about 100 s for an hour's transcript, and longer for audio, which is
transcribed first. That used to happen inside the submitting request: a proxy with
a 60 s limit would cut the connection while the server carried on, and the teacher
was left not knowing whether to submit again. Now the request saves what was
submitted, creates the lecture as `processing` and answers at once. `process` runs
in a background task and writes the result, or a sentence saying why it failed, back
to the lecture. The page waiting on it polls `GET /lectures/{id}`.

The same honest limitation as class materials: the task runs inside the web process
(FastAPI BackgroundTasks). If the server restarts mid-run, nothing will ever finish
that lecture, so `reclaim_if_orphaned` turns it into a failure the teacher can act
on instead of a spinner. A durable queue with a separate worker is the real fix.
"""
import json
import logging
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.export.html_renderer import render_html
from app.ai.export.pdf_generator import generate_pdf
from app.ai.llm.llm_client import ai_failure_detail
from app.ai.llm.notes import generate_notes_from_transcript
from app.ai.pipeline.chunking import chunk_transcript
from app.ai.pipeline.lecture_pipeline import process_lecture
from app.core.constants import LectureSourceType, LectureStatus
from app.models.lecture import Lecture
from app.models.syllabus import SyllabusTopic
from app.models.teaching_plan import PlannedClassTopic
from app.models.transcript import Transcript
from app.services.lecture_service import LectureService
from app.services.lecture_submissions import release
from app.services.syllabus_alignment_service import run_lecture_alignment

logger = logging.getLogger(__name__)

OUTPUT_DIR = Path("outputs")
DEBUG_DIR = Path("debug_outputs")

TRANSCRIPT_FAILED = (
    "The notes could not be made from this transcript. Submit it again; if it "
    "fails again, try a shorter part of the lecture."
)
AUDIO_FAILED = (
    "The recording could not be turned into notes. Check that it plays, then "
    "submit it again."
)
INTERRUPTED = (
    "Processing stopped before it finished, because the server restarted. "
    "Submit the lecture again."
)

# A lecture still `processing` that this process is not working on, and that was
# last touched before this process started, was left behind by a restart. Anything
# untouched for longer than the longest plausible run is given up on regardless.
STARTED_AT = datetime.now(UTC)
GIVE_UP_AFTER = timedelta(hours=3)
_running: set[UUID] = set()
_running_lock = threading.Lock()


def process(db: Session, lecture_id: UUID) -> None:
    """Make the notes for one submitted lecture and record the outcome. Never raises."""
    lecture = db.get(Lecture, lecture_id)
    if lecture is None or lecture.status != LectureStatus.PROCESSING:
        return
    audio = lecture.source_type == LectureSourceType.AUDIO
    with _running_lock:
        _running.add(lecture_id)
    try:
        if audio:
            _notes_from_audio(db, lecture)
        else:
            _notes_from_transcript(db, lecture)
        db.commit()
    except Exception as exc:
        logger.exception("Processing lecture %s failed", lecture_id)
        db.rollback()
        _fail(db, lecture_id,
              ai_failure_detail(exc, AUDIO_FAILED if audio else TRANSCRIPT_FAILED))
        return
    finally:
        with _running_lock:
            _running.discard(lecture_id)
    # Alignment opens its own session and records its own failures.
    run_lecture_alignment(lecture_id)


def run_lecture_processing(lecture_id: UUID, claim_key: tuple[str, str] | None = None) -> None:
    """Background entry point: owns its own session, like the alignment runner.

    `claim_key` is the submission guard taken by the request; it is held until the
    run ends, so the same lecture submitted again meanwhile is refused (409)
    instead of processed twice.
    """
    from app.database.session import SessionLocal

    try:
        with SessionLocal() as db:
            process(db, lecture_id)
    except Exception:
        logger.exception("Lecture processing task failed for %s", lecture_id)
    finally:
        if claim_key is not None:
            release(claim_key)


def reclaim_if_orphaned(db: Session, lecture: Lecture) -> bool:
    """Fail a lecture that a restart left `processing`, so the teacher can resubmit."""
    if lecture.status != LectureStatus.PROCESSING:
        return False
    with _running_lock:
        running = lecture.id in _running
    last = lecture.updated_at
    if last is None:
        return False
    if last.tzinfo is None:
        last = last.replace(tzinfo=UTC)
    orphaned = (not running and last < STARTED_AT) or (
        last < datetime.now(UTC) - GIVE_UP_AFTER
    )
    if not orphaned:
        return False
    lecture.status = LectureStatus.FAILED
    lecture.processing_error = INTERRUPTED
    db.commit()
    return True


def _notes_from_transcript(db: Session, lecture: Lecture) -> None:
    transcript = db.scalar(select(Transcript).where(Transcript.lecture_id == lecture.id))
    if transcript is None:
        raise ValueError("The submitted transcript was not saved")
    session_dir = Path(lecture.debug_path) if lecture.debug_path else DEBUG_DIR / str(lecture.id)
    session_dir.mkdir(parents=True, exist_ok=True)

    chunks = chunk_transcript(transcript.content)
    (session_dir / "02_chunks.json").write_text(
        json.dumps(chunks, ensure_ascii=False, indent=2), encoding="utf-8")
    notes = generate_notes_from_transcript(transcript.content, chunks)
    (session_dir / "04_final_notes.json").write_text(
        json.dumps(notes, ensure_ascii=False, indent=2), encoding="utf-8")

    pdf_path = OUTPUT_DIR / f"{session_dir.name}_notes.pdf"
    html_path = OUTPUT_DIR / f"{session_dir.name}_notes.html"
    generate_pdf(notes, str(pdf_path))
    render_html(notes, str(html_path))

    service = LectureService(db)
    service.save_note(lecture=lecture, title=notes.get("title", lecture.title),
                      content=notes, pdf_path=str(pdf_path), html_path=str(html_path))
    _complete(service, lecture)


def planned_topic_titles(db: Session, lecture: Lecture) -> list[str]:
    """The syllabus topics planned for the class this lecture was recorded in.

    Only the class's own planned topics, in plan order, are used as transcription
    hints: a hint the lecture never covers can pull an unclear word towards it. A
    lecture recorded outside a planned class gets no hints. Hints only help, so a
    failure to read them is logged and transcription goes ahead without them.
    """
    if not getattr(lecture, "planned_class_id", None):
        return []
    try:
        titles = db.scalars(
            select(SyllabusTopic.title)
            .join(PlannedClassTopic, PlannedClassTopic.syllabus_topic_id == SyllabusTopic.id)
            .where(PlannedClassTopic.planned_class_id == lecture.planned_class_id)
            .order_by(PlannedClassTopic.position)
        ).all()
        return [title for title in titles if isinstance(title, str) and title.strip()]
    except Exception:
        logger.exception("Could not read planned topics for lecture %s", lecture.id)
        return []


def _notes_from_audio(db: Session, lecture: Lecture) -> None:
    result = process_lecture(lecture.source_path,
                             topic_hints=planned_topic_titles(db, lecture))
    service = LectureService(db)
    service.save_transcript(
        lecture=lecture,
        content=result["transcript"],
        language=result.get("language"),
        segments=result.get("segments"),
        transcript_path=str(
            DEBUG_DIR / Path(result["debug_folder"]).name / "01_full_transcript.txt"),
    )
    service.save_note(lecture=lecture, title=result["notes"].get("title", lecture.title),
                      content=result["notes"], pdf_path=result["pdf"],
                      html_path=result["html"])
    lecture.debug_path = result["debug_folder"]
    _complete(service, lecture)


def _complete(service: LectureService, lecture: Lecture) -> None:
    lecture.alignment_status = "pending"
    lecture.processing_error = None
    service.mark_completed(lecture)


def _fail(db: Session, lecture_id: UUID, reason: str) -> None:
    try:
        lecture = db.get(Lecture, lecture_id)
        if lecture is None:
            return
        lecture.status = LectureStatus.FAILED
        lecture.processing_error = reason[:255]
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Could not record the failure of lecture %s", lecture_id)
