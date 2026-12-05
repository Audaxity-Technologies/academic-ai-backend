"""Guards against creating the same lecture twice.

Processing a lecture holds the request open while notes are generated (about
100 s for an hour's transcript). A double click, or a retry after the browser
gave up waiting, used to start a second identical run and produce a duplicate
lecture with duplicate notes.

Two checks:
* in flight: the same content for the same course is already being processed
  (kept in this process; a multi-worker deployment would need a shared lock);
* already saved: the same transcript text is already a lecture in the course.
"""
import hashlib
import threading
from contextlib import contextmanager
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.constants import LectureStatus
from app.models.lecture import Lecture
from app.models.transcript import Transcript

_in_flight: set[tuple[str, str]] = set()
_lock = threading.Lock()

IN_FLIGHT_DETAIL = (
    "This lecture is already being processed. It will appear in the lecture "
    "list when it finishes, so there is no need to submit it again."
)


def fingerprint(content: bytes | str) -> str:
    if isinstance(content, str):
        content = content.strip().encode("utf-8")
    return hashlib.sha256(content).hexdigest()


@contextmanager
def claim(course_id: UUID, digest: str):
    """Hold the (course, content) pair for the duration of processing."""
    key = (str(course_id), digest)
    with _lock:
        if key in _in_flight:
            raise HTTPException(status_code=409, detail=IN_FLIGHT_DETAIL)
        _in_flight.add(key)
    try:
        yield
    finally:
        with _lock:
            _in_flight.discard(key)


def reject_saved_transcript(db: Session, course_id: UUID, transcript: str) -> None:
    """409 if this exact transcript is already a (non-failed) lecture in the course."""
    existing = db.scalar(
        select(Lecture.title)
        .join(Transcript, Transcript.lecture_id == Lecture.id)
        .where(
            Lecture.course_id == course_id,
            Lecture.status != LectureStatus.FAILED,
            Transcript.content == transcript,
        )
        .limit(1)
    )
    if existing is not None:
        raise HTTPException(
            status_code=409,
            detail=f'This transcript was already added to the course as "{existing}".',
        )
