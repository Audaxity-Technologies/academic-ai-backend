"""Guards against creating the same lecture twice.

Notes take about 100 s for an hour's transcript. A double click, or a second
submission while the first was still running, used to start a second identical run
and produce a duplicate lecture with duplicate notes.

Two checks:
* in flight: the same content for the same course is already being processed.
  The claim lives in `app.core.shared_state` — this process without `REDIS_URL`,
  Redis with it — so it holds across several API workers rather than only within
  one. Processing runs in the background, so the request takes the claim with
  `hold` and the run gives it back with `release` when it ends;
* already saved: the same transcript text is already a lecture in the course.
"""
import hashlib
from contextlib import contextmanager
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.constants import LectureStatus
from app.models.lecture import Lecture
from app.models.transcript import Transcript

from app.core import shared_state

# Longer than any legitimate run — an hour's lecture takes about 100 seconds —
# so a claim is never released under a run that is still going. It exists only
# so that a process killed mid-lecture does not refuse that lecture forever:
# with the claim in Redis it would outlive the process that took it.
CLAIM_SECONDS = 3 * 60 * 60

IN_FLIGHT_DETAIL = (
    "This lecture is already being processed. It will appear in the lecture "
    "list when it finishes, so there is no need to submit it again."
)


def fingerprint(content: bytes | str) -> str:
    if isinstance(content, str):
        content = content.strip().encode("utf-8")
    return hashlib.sha256(content).hexdigest()


def hold(course_id: UUID, digest: str) -> tuple[str, str]:
    """Claim the (course, content) pair, or 409 if it is already being processed."""
    key = (str(course_id), digest)
    if not shared_state.claims.hold(_name(key), CLAIM_SECONDS):
        raise HTTPException(status_code=409, detail=IN_FLIGHT_DETAIL)
    return key


def release(key: tuple[str, str]) -> None:
    """Give a claim back. Safe to call twice."""
    shared_state.claims.release(_name(key))


def _name(key: tuple[str, str]) -> str:
    return f"lecture:{key[0]}:{key[1]}"


@contextmanager
def claim(course_id: UUID, digest: str):
    """Hold the (course, content) pair for the duration of a block."""
    key = hold(course_id, digest)
    try:
        yield
    finally:
        release(key)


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
