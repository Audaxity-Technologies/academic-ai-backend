"""Speaking with the tutor, with no turn-taking lag.

The request/response tutor costs about eight seconds between a student finishing
a question and hearing a reply, and the measurements in `docs/VOICE_LATENCY.md`
show why: three HTTP round trips in strict order, each paid in full. Speech to
text cannot start until they stop talking, the answer cannot start until the
transcript exists, and the voice cannot start until the answer does.

A live session collapses all three into one streaming connection. Audio goes up
as it is spoken, audio comes back as it is generated, and the student can
interrupt mid-sentence — which is the thing that actually makes a conversation
feel like one.

## What is grounded, and how

The HTTP tutor retrieves course material per question and cites it. A live model
cannot be handed a question first and material second, so the material goes in up
front, as a briefing built from the teacher's **approved** notes in teaching
order, and the system instruction forbids going beyond it.

That preserves the product's actual promise — the tutor answers from this
teacher's notes, not from the internet — and keeps the refusal that matters: when
the course does not cover something, it says so rather than filling the silence.
Spoken citations are the voice-native form: "that was in your moment of inertia
class" rather than "[1]".

The briefing is capped. A course with forty lectures will not fit in a system
instruction, and the honest next step for that case is tool-calling retrieval —
the Live API supports it — rather than a silently truncated briefing. `BRIEFING_
BUDGET` is where that limit bites, and `briefing_was_truncated` reports it rather
than hiding it.

## What a session costs, and what stops it

A live session is not a countable request, so the per-request AI allowance does
not fit it. Two limits apply instead: one session per person at a time, and a
hard ceiling on how long one may last. Both exist because a forgotten open tab is
otherwise a meter running all night.
"""
from __future__ import annotations

import logging
import os
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.constants import NoteStatus
from app.models.note import Note
from app.models.lecture import Lecture
from app.models.user import User

logger = logging.getLogger(__name__)

# Gemini's live models take audio in and give audio out over one socket.
MODEL = os.getenv("GEMINI_LIVE_MODEL", "gemini-3.8-live")

# How much of the course goes into the system instruction. Roughly 24k characters
# is a few thousand tokens: comfortable for a term of one subject, and the point
# at which a bigger course needs retrieval rather than a bigger prompt.
BRIEFING_BUDGET = 24_000

# A session ends itself after this long. Not a guess at how long a student talks
# — a ceiling on what one forgotten tab can spend.
MAX_SESSION_SECONDS = 15 * 60

# Silence for this long ends it too: a student who walked away is not in a
# conversation, and the socket is still costing.
IDLE_SECONDS = 90

SYSTEM_INSTRUCTION = """\
You are a tutor for one course, speaking aloud with one student.

The COURSE MATERIAL below is the notes their teacher wrote and approved. It is
everything you know about this course.

How to answer:
- Answer from the course material. Where it does not cover something, say so
  plainly and offer what the material does cover instead. Never fill a gap with
  what you know from elsewhere; a confident wrong answer in the student's own
  subject is worse than no answer.
- Say which class something came from when it helps — "that was in your moment
  of inertia class" — because the student can go and read it.
- You are speaking, not writing. Short sentences. No headings, no bullet points,
  no markdown, no "[1]". Read formulas the way a teacher says them out loud.
- Keep a first answer to a few sentences, then stop and let them come back. This
  is a conversation; they can interrupt you, and they should.
- Use their teacher's terminology and notation, not a textbook's.

COURSE MATERIAL
===============
{briefing}
"""


@dataclass
class Briefing:
    """The course, as much of it as fits, ready for the system instruction."""

    text: str
    lectures: int
    truncated: bool

    @property
    def empty(self) -> bool:
        return not self.text.strip()


def build_briefing(db: Session, course_id: UUID, user: User) -> Briefing:
    """The approved notes for a course, in teaching order, within budget.

    Approved only, whoever is asking. A teacher trying the live tutor is hearing
    what their students will hear, and a draft they have not published yet is
    not part of that.
    """
    rows = db.execute(
        select(Note, Lecture.title)
        .join(Lecture, Lecture.id == Note.lecture_id)
        .where(Lecture.course_id == course_id,
               Note.status == NoteStatus.APPROVED)
        .order_by(Lecture.created_at)
    ).all()

    parts: list[str] = []
    used = 0
    truncated = False
    counted = 0
    for note, lecture_title in rows:
        title = note.title or lecture_title or "Untitled class"
        body = _readable(note.content or {})
        if not body:
            continue
        block = f"## {title}\n{body}\n"
        if used + len(block) > BRIEFING_BUDGET:
            truncated = True
            break
        parts.append(block)
        used += len(block)
        counted += 1

    return Briefing(text="\n".join(parts), lectures=counted, truncated=truncated)


def _readable(content: dict) -> str:
    """A note's body as plain prose, for a model that is going to speak it."""
    pieces: list[str] = []
    summary = content.get("summary")
    if isinstance(summary, str) and summary.strip():
        pieces.append(summary.strip())
    for section in content.get("sections") or []:
        if not isinstance(section, dict):
            continue
        heading = str(section.get("heading") or "").strip()
        body = str(section.get("body") or section.get("content") or "").strip()
        if heading and body:
            pieces.append(f"{heading}: {body}")
        elif body:
            pieces.append(body)
    for question in content.get("questions_and_answers") or []:
        if isinstance(question, dict):
            q = str(question.get("question") or "").strip()
            a = str(question.get("answer") or "").strip()
            if q and a:
                pieces.append(f"Q: {q} A: {a}")
    return "\n".join(pieces)


def system_instruction(briefing: Briefing) -> str:
    return SYSTEM_INSTRUCTION.format(briefing=briefing.text)


# -- one session per person -------------------------------------------------

_open: dict[str, datetime] = {}
_open_lock = threading.Lock()


class AlreadyTalking(Exception):
    """This person already has a live session open somewhere."""


def claim_session(user_id: UUID) -> str:
    """Take this person's single live slot, or refuse.

    Kept in this process deliberately: a live session *is* a socket held by this
    process, so a claim that outlived the process would refuse a student whose
    session died with the server that was holding it. The shared-state store is
    for things that must agree across workers; this one must not.
    """
    key = str(user_id)
    with _open_lock:
        if key in _open:
            raise AlreadyTalking(
                "You already have a voice conversation open in another tab. "
                "Close it and try again.")
        _open[key] = datetime.now(UTC)
    return key


def release_session(key: str) -> None:
    with _open_lock:
        _open.pop(key, None)


def live_available() -> bool:
    return bool(os.getenv("GEMINI_API_KEY"))
