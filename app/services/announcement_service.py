"""Finding what the class was told, and getting it approved before it is passed on.

The extraction prompt is the whole risk here, so it is written to refuse rather
than to find. A model asked to "pull out the announcements" from an hour of
teaching will always produce some, because producing some is what it is for —
and a hallucinated test tomorrow sends thirty students into a night of
revision for nothing.

So the instruction is explicit that most classes contain none, that only the
teacher's own instructions to the class count, and that anything not said is
not an announcement. Nothing reaches a student without a teacher reading it
back, and the teacher sees the sentence that was actually heard beside it.
"""
from __future__ import annotations

import json
import logging
from datetime import UTC, date, datetime
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.constants import UserRole
from app.models.announcement import (
    KINDS,
    SOURCE_SPOKEN,
    SOURCE_TEACHER,
    STATUS_DISMISSED,
    STATUS_PENDING,
    STATUS_PUBLISHED,
    Announcement,
)
from app.models.course import Course
from app.models.lecture import Lecture
from app.models.user import User

logger = logging.getLogger(__name__)

NOT_THE_TEACHER = "Only the teacher of this course can manage announcements."
NOT_FOUND = "That announcement is no longer there."

EXTRACTION_PROMPT = """\
Below is the transcript of one class. Find the things the teacher told the class
that are NOT part of the subject being taught: instructions, warnings and
arrangements a student who missed the class would need to know.

Examples of what counts:
- "There is a surprise test on Thursday."
- "Bring your lab manual next class."
- "The assignment deadline has moved to Monday."
- "There is no class on Friday."

What does NOT count, and must never be returned:
- Anything about the subject itself. Explanations, examples, formulas and
  worked problems are the lesson, not an announcement.
- Anything the teacher did not actually say. Do not infer, complete or tidy.
- Advice with no instruction in it ("you should all practise more").
- Anything you are not sure you heard. A transcript is imperfect; where a word
  is unclear, leave it out.

**Most classes contain no announcements at all. Returning an empty list is the
correct and common answer.** A wrong announcement is far more costly than a
missed one: students act on these.

For each one, return:
- "text": one plain sentence a student can read, in the third person.
- "heard": the teacher's own words from the transcript, quoted exactly.
- "kind": one of "test", "bring", "deadline", "schedule", "other".
- "when": the date in YYYY-MM-DD if the teacher gave one that can be resolved
  from TODAY below, otherwise null. Do not guess a date from "soon" or "next
  week" unless the teacher named a day.

TODAY IS {today}.

Return JSON: {{"announcements": [...]}} and nothing else.

TRANSCRIPT
==========
{transcript}
"""


def extract_from_transcript(transcript: str, today: date | None = None) -> list[dict]:
    """Ask the model what the class was told. Returns [] on any doubt."""
    from app.ai.llm.llm_client import llm_client

    text = (transcript or "").strip()
    if not text:
        return []
    prompt = EXTRACTION_PROMPT.format(
        today=(today or datetime.now(UTC).date()).isoformat(), transcript=text)
    try:
        answer = llm_client.generate_content(
            prompt=prompt, response_mime_type="application/json", max_retries=1)
    except Exception:
        # An outage must not fail the lecture: notes are the point, and the
        # announcements can be added by the teacher by hand.
        logger.warning("Announcement extraction unavailable for this lecture")
        return []
    return _clean(answer)


def _clean(answer) -> list[dict]:
    """Keep only well-formed items. Anything odd is dropped, not repaired."""
    if isinstance(answer, str):
        try:
            answer = json.loads(answer)
        except json.JSONDecodeError:
            return []
    if not isinstance(answer, dict):
        return []
    found = []
    for item in answer.get("announcements") or []:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        kind = str(item.get("kind") or "other").strip().lower()
        when = item.get("when")
        happens_on = None
        if isinstance(when, str) and when.strip():
            try:
                happens_on = date.fromisoformat(when.strip()[:10])
            except ValueError:
                happens_on = None
        found.append({
            "text": text[:2000],
            "heard": (str(item.get("heard") or "").strip() or None),
            "kind": kind if kind in KINDS else "other",
            "happens_on": happens_on,
        })
    return found


def record_for_lecture(db: Session, lecture: Lecture, transcript: str) -> int:
    """Extract and store this class's announcements as pending. Never raises."""
    try:
        found = extract_from_transcript(transcript)
        if not found:
            return 0
        # A lecture processed twice (a retry) must not offer the teacher the
        # same announcements again beside the ones they already answered.
        existing = set(db.scalars(
            select(Announcement.text).where(
                Announcement.lecture_id == lecture.id)))
        added = 0
        for item in found:
            if item["text"] in existing:
                continue
            db.add(Announcement(
                course_id=lecture.course_id, lecture_id=lecture.id,
                source=SOURCE_SPOKEN, status=STATUS_PENDING, **item))
            added += 1
        db.commit()
        return added
    except Exception:
        logger.exception("Could not record announcements for lecture %s", lecture.id)
        db.rollback()
        return 0


class AnnouncementService:
    def __init__(self, db: Session):
        self.db = db

    def for_course(self, course: Course, user: User) -> list[Announcement]:
        """What this person may see, newest first.

        A student sees what the teacher published. The teacher sees everything,
        because the pending ones are the work.
        """
        query = select(Announcement).where(Announcement.course_id == course.id)
        if user.role != UserRole.TEACHER:
            query = query.where(Announcement.status == STATUS_PUBLISHED)
        return list(self.db.scalars(
            query.order_by(Announcement.created_at.desc())))

    def waiting(self, course_id: UUID) -> int:
        return len(list(self.db.scalars(
            select(Announcement.id).where(
                Announcement.course_id == course_id,
                Announcement.status == STATUS_PENDING))))

    def write(self, course: Course, teacher: User, text: str,
              kind: str = "other", happens_on: date | None = None) -> Announcement:
        """The teacher's own announcement. Published as written, by definition.

        No approval step: they are the approver, and asking someone to approve
        the sentence they just typed is a dialog box, not a safeguard.
        """
        self._must_teach(course, teacher)
        row = Announcement(
            course_id=course.id, source=SOURCE_TEACHER,
            kind=kind if kind in KINDS else "other",
            text=text.strip(), happens_on=happens_on,
            status=STATUS_PUBLISHED, created_by_id=teacher.id,
            approved_by_id=teacher.id, approved_at=datetime.now(UTC))
        self.db.add(row)
        self.db.commit()
        self.db.refresh(row)
        return row

    def approve(self, course: Course, teacher: User, announcement_id: UUID,
                text: str | None = None) -> Announcement:
        """Pass it on to the class, as it stands or as the teacher rewrote it.

        A rewrite changes `source` to the teacher's: once the words are theirs,
        presenting them as something heard in class would be wrong about who
        said what.
        """
        row = self._pending(course, teacher, announcement_id)
        if text is not None and text.strip() and text.strip() != row.text:
            row.text = text.strip()
            row.source = SOURCE_TEACHER
        row.status = STATUS_PUBLISHED
        row.approved_by_id = teacher.id
        row.approved_at = datetime.now(UTC)
        self.db.commit()
        self.db.refresh(row)
        return row

    def dismiss(self, course: Course, teacher: User,
                announcement_id: UUID) -> Announcement:
        """Throw it away — and keep the row, so it is not offered again."""
        row = self._pending(course, teacher, announcement_id)
        row.status = STATUS_DISMISSED
        row.approved_by_id = teacher.id
        row.approved_at = datetime.now(UTC)
        self.db.commit()
        return row

    def _pending(self, course: Course, teacher: User,
                 announcement_id: UUID) -> Announcement:
        self._must_teach(course, teacher)
        row = self.db.scalar(select(Announcement).where(
            Announcement.id == announcement_id,
            Announcement.course_id == course.id,
            Announcement.status == STATUS_PENDING))
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, NOT_FOUND)
        return row

    @staticmethod
    def _must_teach(course: Course, teacher: User) -> None:
        if teacher.role != UserRole.TEACHER or course.teacher_id != teacher.id:
            raise HTTPException(status.HTTP_403_FORBIDDEN, NOT_THE_TEACHER)
