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
from app.core.config import settings
from app.core.constants import (
    UNTITLED_LECTURE,
    LectureSourceType,
    LectureStatus,
)
from app.models.lecture import Lecture
from app.models.syllabus import SyllabusTopic
from app.models.teaching_plan import PlannedClassTopic
from app.models.transcript import Transcript
from app.services.lecture_service import LectureService
from app.services.storage import get_storage, lecture_key
from app.services.stored_files import file_for_processing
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
TRANSCRIPT_UNUSABLE = (
    "Nothing teachable could be found in this transcript, so there are no notes "
    "to review. Check that the right text was pasted, then submit it again."
)
AUDIO_UNUSABLE = (
    "The recording was transcribed, but nothing teachable could be found in it. "
    "This usually means the audio was unclear, silent, or not a lecture. Listen "
    "to the recording, then submit it again."
)


class UnusableNotes(Exception):
    """The model answered, but the answer holds nothing a student could read.

    A model given a garbled or empty transcript does the right thing and refuses
    to invent a lecture — it returns a note whose body is empty and whose summary
    explains why. Saving that as a finished lecture was wrong twice over: the
    teacher's dashboard said "Notes ready" for a lecture that produced nothing,
    and `processing_error` stayed NULL, so the retry button this project added
    for failed lectures never appeared on the one case that most needs it.

    "The model produced nothing usable" is a failure, and is recorded as one.
    """


def _usable(notes: dict) -> bool:
    """Whether generated notes hold anything a student could actually read.

    Judged on the body alone. A note with no sections has nothing to read no
    matter what its title or summary claim, and both are present even when the
    model is explaining that it could not do the job.
    """
    if not isinstance(notes, dict):
        return False
    return bool(notes.get("sections"))


def _adopt_generated_title(lecture: Lecture, notes: dict) -> None:
    """Let the notes name the lecture, when the teacher did not name it.

    An uploaded lecture falls back to the file's own name, which for a recording
    made by a phone or a browser is an upload hash — several lectures here are
    called `8b162721e0e7442a81817a82d30bbd24_lecture`, and that is what the
    teacher's dashboard shows. The model has already read the whole transcript
    and titled the notes; that title is the better name.

    Only when the current title still equals the file's own stem, so a title the
    teacher typed is never overwritten.
    """
    generated = (notes or {}).get("title")
    if not isinstance(generated, str) or not generated.strip():
        return
    if lecture.title == UNTITLED_LECTURE:
        lecture.title = generated.strip()[:255]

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
    except UnusableNotes as exc:
        # Not an error in the pipeline: the model worked and found nothing to
        # teach. Its own sentence says so, and `ai_failure_detail` would replace
        # it with the generic "could not be made" wording.
        logger.info("Lecture %s produced no usable notes", lecture_id)
        db.rollback()
        _fail(db, lecture_id, str(exc))
        return
    except Exception as exc:
        logger.exception("Processing lecture %s failed", lecture_id)
        db.rollback()
        _fail(db, lecture_id,
              ai_failure_detail(exc, AUDIO_FAILED if audio else TRANSCRIPT_FAILED))
        return
    finally:
        with _running_lock:
            _running.discard(lecture_id)

    # What the class was told that was not the lesson: "there is a test on
    # Thursday", "bring your lab manual". It is in the transcript already, and
    # it is the part a student who missed the class most needs. Nothing here
    # reaches a student until the teacher approves it, and a failure is
    # swallowed: the notes are the point, and announcements can be typed.
    _record_announcements(db, lecture_id)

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
    # With a queue the work happens in another process, so this one having restarted
    # says nothing about it. Failing the lecture here told the teacher to submit it
    # again while the worker was still making its notes.
    ours = not settings.REDIS_URL.strip()
    orphaned = (ours and not running and last < STARTED_AT) or (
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

    content = transcript.content
    # Give the connection back before the model call. A session keeps its pooled
    # connection from the first query until commit, and this call takes minutes:
    # on a five-connection pool, two lectures and a tutor question held every
    # connection and the rest of the site queued behind them (2026-12 audit).
    # Nothing is pending here; the session reconnects for the writes below.
    db.commit()

    chunks = chunk_transcript(content)
    (session_dir / "02_chunks.json").write_text(
        json.dumps(chunks, ensure_ascii=False, indent=2), encoding="utf-8")
    notes = generate_notes_from_transcript(content, chunks)
    (session_dir / "04_final_notes.json").write_text(
        json.dumps(notes, ensure_ascii=False, indent=2), encoding="utf-8")

    pdf_path = OUTPUT_DIR / f"{session_dir.name}_notes.pdf"
    html_path = OUTPUT_DIR / f"{session_dir.name}_notes.html"
    generate_pdf(notes, str(pdf_path))
    render_html(notes, str(html_path))

    if not _usable(notes):
        raise UnusableNotes(TRANSCRIPT_UNUSABLE)

    service = LectureService(db)
    # Same reasoning as the audio path: the generated files are written to this
    # machine, then kept somewhere that outlives it, and the keys are what is recorded.
    pdf_key, html_key = _store_generated(
        lecture, {"pdf": str(pdf_path), "html": str(html_path)})
    service.save_note(lecture=lecture, title=notes.get("title", lecture.title),
                      content=notes, pdf_path=pdf_key, html_path=html_key)
    _adopt_generated_title(lecture, notes)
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
    # The recording lives in the object store, and Whisper wants a path. On the local
    # backend this is the file itself; on an object store it is streamed to a
    # temporary file that is removed as soon as the pipeline is done with it.
    suffix = Path(lecture.source_path or "").suffix or ".webm"
    source_path = lecture.source_path
    hints = planned_topic_titles(db, lecture)
    # Transcription and note writing take minutes; hold no pooled connection
    # through them (see _notes_from_transcript).
    db.commit()
    with file_for_processing(source_path, suffix=suffix) as audio:
        result = process_lecture(str(audio), topic_hints=hints)
    service = LectureService(db)
    service.save_transcript(
        lecture=lecture,
        content=result["transcript"],
        language=result.get("language"),
        segments=result.get("segments"),
        transcript_path=str(
            DEBUG_DIR / Path(result["debug_folder"]).name / "01_full_transcript.txt"),
    )
    if not _usable(result["notes"]):
        lecture.debug_path = result["debug_folder"]
        # Kept before failing: `process` rolls back, and transcribing an hour of
        # audio is the expensive part. The teacher can read what was heard, and
        # decide whether to try again or record again.
        db.commit()
        raise UnusableNotes(AUDIO_UNUSABLE)

    # The pipeline wrote the PDF and the HTML to this machine's disk, which on a
    # hosted deployment does not outlive the process. Keep them where a student can
    # still reach them tomorrow, and record the keys rather than the paths.
    pdf_key, html_key = _store_generated(lecture, result)
    service.save_note(lecture=lecture, title=result["notes"].get("title", lecture.title),
                      content=result["notes"], pdf_path=pdf_key,
                      html_path=html_key)
    _adopt_generated_title(lecture, result["notes"])
    lecture.debug_path = result["debug_folder"]
    _complete(service, lecture)


def _store_generated(lecture: Lecture, result: dict) -> tuple[str | None, str | None]:
    """Put the generated notes files in the store and return their keys.

    A failure here must not throw away a lecture that transcribed and generated
    correctly: the notes themselves are in the database. The lecture keeps its notes
    and loses only the downloadable copies, which an edit regenerates.
    """
    institution = getattr(getattr(lecture, "course", None), "institution_id", None)
    storage = get_storage()
    keys: list[str | None] = []
    for field, content_type in (("pdf", "application/pdf"), ("html", "text/html")):
        source = result.get(field)
        if not source:
            keys.append(None)
            continue
        try:
            key = lecture_key(institution, lecture.course_id, lecture.id,
                              Path(source).name)
            storage.put(key, Path(source), content_type=content_type)
            keys.append(key)
        except Exception:
            logger.warning("Could not store the generated %s for lecture %s",
                           field, lecture.id, exc_info=True)
            keys.append(None)
    return keys[0], keys[1]


def _complete(service: LectureService, lecture: Lecture) -> None:
    lecture.alignment_status = "pending"
    lecture.processing_error = None
    service.mark_completed(lecture)


def _record_announcements(db: Session, lecture_id: UUID) -> None:
    """Pull this class's announcements out of its transcript. Never raises."""
    try:
        from app.services.announcement_service import record_for_lecture

        lecture = db.get(Lecture, lecture_id)
        if lecture is None:
            return
        transcript = db.scalar(
            select(Transcript).where(Transcript.lecture_id == lecture_id))
        if transcript is None or not transcript.content:
            return
        found = record_for_lecture(db, lecture, transcript.content)
        if found:
            logger.info("Lecture %s has %d announcement(s) for review",
                        lecture_id, found)
    except Exception:
        logger.exception("Announcement extraction failed for lecture %s", lecture_id)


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
