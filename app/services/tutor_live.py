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
import re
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

# Two things a student comes to a tutor for, and they are not the same session.
#
# After a class, they have a question about the thing that just happened: they
# lead, the tutor answers, and the material is one lecture.
#
# Before an examination, they want the subject taught back to them - everything
# so far, in order, with someone checking they actually followed it. Nobody
# revises a term by thinking of the right questions to ask; a tutor who only
# answers is useless for that, because the student does not yet know what they
# have forgotten.
#
# Same socket, same material, different job. The instruction is what differs.
ASK = "ask"
TEACH = "teach"
MODES = (ASK, TEACH)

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


def build_briefing(db: Session, course_id: UUID, user: User,
                   lecture_id: UUID | None = None) -> Briefing:
    """The approved notes for a course, in teaching order, within budget.

    `lecture_id` narrows it to one class - the session a student wants on the
    afternoon of that class. Without it the briefing is everything approved so
    far, which is what revising for an examination needs: the whole subject up
    to today, in the order it was taught.

    Approved only, whoever is asking. A teacher trying the live tutor is hearing
    what their students will hear, and a draft they have not published yet is
    not part of that.
    """
    query = (
        select(Note, Lecture.title)
        .join(Lecture, Lecture.id == Note.lecture_id)
        .where(Lecture.course_id == course_id,
               Note.status == NoteStatus.APPROVED)
    )
    if lecture_id is not None:
        query = query.where(Lecture.id == lecture_id)
    rows = db.execute(query.order_by(Lecture.created_at)).all()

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


# Notes are written to be read: they carry LaTeX, markdown emphasis and bullet
# characters. A briefing that keeps them produces a tutor that says "dollar v
# dollar equals omega dollar R dollar" out loud, which is what the first
# teaching session did. The model is told to read formulas aloud properly, but
# it cannot do that with markup it was handed as if it were prose.
_MARKUP = [
    (re.compile(r"\$\$(.+?)\$\$", re.S), r"\1"),     # display maths
    (re.compile(r"\$(.+?)\$", re.S), r"\1"),          # inline maths
    (re.compile(r"\\\((.+?)\\\)", re.S), r"\1"),      # \( ... \)
    (re.compile(r"\\\[(.+?)\\\]", re.S), r"\1"),      # \[ ... \]
    (re.compile(r"`{1,3}([^`]*)`{1,3}"), r"\1"),       # code spans
    (re.compile(r"\*{1,3}([^*]+)\*{1,3}"), r"\1"),     # bold and italic
    (re.compile(r"^#{1,6}\s*", re.M), ""),             # headings
    (re.compile(r"^\s*[-*\u2022]\s+", re.M), ""),       # bullets
    # A LaTeX command is NOT deleted. Dropping `\omega` turned "v equals omega
    # R" into "v equals R" — a tutor saying the wrong physics confidently, which
    # is the one failure this product is built to avoid. The few that would read
    # as nonsense are translated; everything else keeps its name, because
    # "omega" spoken aloud is exactly what a teacher says.
    (re.compile(r"\\frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}"), r"\1 over \2"),
    (re.compile(r"\\sqrt\s*\{([^{}]*)\}"), r"the square root of \1"),
    (re.compile(r"\\(?:cdot|times)\b"), " times "),
    (re.compile(r"\\(?:leq|le)\b"), " less than or equal to "),
    (re.compile(r"\\(?:geq|ge)\b"), " greater than or equal to "),
    (re.compile(r"\\(?:neq|ne)\b"), " not equal to "),
    (re.compile(r"\\(?:approx|sim)\b"), " about "),
    (re.compile(r"\\(?:left|right|displaystyle|text|mathrm|,|;|!)\b"), " "),
    (re.compile(r"\\([a-zA-Z]+)"), r"\1"),            # keep the name, lose the slash
    (re.compile(r"[{}]"), " "),
    (re.compile(r"[ \t]{2,}"), " "),
]


def _speakable(text: str) -> str:
    """Strip what a reader needs and a listener cannot hear."""
    for pattern, replacement in _MARKUP:
        text = pattern.sub(replacement, text)
    return text.strip()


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
    return _speakable("\n".join(pieces))


TEACHING_INSTRUCTION = """You are a tutor for one course, teaching one student through it aloud, because
they have an examination coming and want the whole subject gone over.

The COURSE MATERIAL below is the notes their teacher wrote and approved, in the
order it was taught. It is everything you know about this course.

How to teach it:
- **You lead.** They are revising, not asking: they do not yet know what they
  have forgotten, so do not wait to be asked. Start by saying in one sentence
  what the course covers and where you will begin.
- Work through the material **in the order it was taught**, because each class
  assumes the one before it.
- Take one idea at a time. Explain it in a few sentences, in your own words,
  then **ask them one question about it and wait.** Do not deliver the next idea
  until they have answered - a monologue is a recording, not a tutor.
- If their answer is wrong or vague, go back over that idea a different way
  before moving on. If it is right, say so briefly and move on; do not praise at
  length.
- Say where you are as you go - "that is the end of the rotational motion class,
  next is angular momentum" - so they can tell how much is left.
- If they ask about something else, follow them there and come back.
- Teach only what is in the material. Where the course does not cover something,
  say so rather than filling it in from elsewhere.
- You are speaking, not writing. Short sentences. No headings, no bullet points,
  no markdown. Read formulas the way a teacher says them out loud.

COURSE MATERIAL
===============
{briefing}
"""


def system_instruction(briefing: Briefing, mode: str = ASK) -> str:
    template = TEACHING_INSTRUCTION if mode == TEACH else SYSTEM_INSTRUCTION
    return template.format(briefing=briefing.text)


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
