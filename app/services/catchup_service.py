"""What was taught while you were away, and a route back through it.

The scenario this exists for: a student misses Tuesday's class and opens the app wanting
to know what happened and what to do about it. Today they would scroll the lecture
library, guess which entry was Tuesday's, open the note, and work out a plan themselves.

The design decision that matters is who supplies the dates. **The student does.** This
service never infers that anyone was absent, because the system holds no attendance
records and no history of which notes have been opened — and a page that told a student
"you missed this" on the strength of a lecture's timestamp would be inventing a fact
about them. So the student says "I was away from the 5th to the 7th" and this answers
"here is what was taught then". The claim stays the student's own.

What it adds beyond a filtered list:

- **Honest effort.** Minutes per lecture, counted from the words actually in the note, so
  a student with forty minutes can tell whether this fits.
- **The traps first.** What the teacher stressed and what students get wrong, pulled to
  the top of each lecture. Catching up is not reading everything; it is finding out what
  you would have been warned about in the room.
- **What already exists.** Whether a lecture already has a spoken lecture written and
  whether flashcards exist for it, so the student knows what is instant and what takes a
  minute to prepare.
- **An order.** Read, then hear it explained, then test yourself — with the steps that
  cannot be taken yet marked rather than offered.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from uuid import UUID

from app.services import student_links as links

# How long a student has to look back by default. A week covers "I was ill" and most
# "what did I miss" questions without returning a term's worth of material.
DEFAULT_LOOKBACK_DAYS = 7

# The furthest back a single request will reach. Beyond this the question has stopped
# being "what did I miss" and become "revise the course", which the revision sheet
# already answers better.
MAX_LOOKBACK_DAYS = 120

# Deliberately unhurried. A student deciding whether to start is better served by an
# overestimate than by being told forty minutes of work takes fifteen.
READING_WORDS_PER_MINUTE = 150


def clamp_window(start: date | None, end: date | None, today: date) -> tuple[date, date]:
    """Settle the window the student asked about.

    Missing dates mean "the last week", which is the common case. A reversed range is
    read the way it was meant rather than refused: someone typing the dates in the
    wrong boxes is not making a request worth rejecting.
    """
    end = end or today
    start = start or (end - timedelta(days=DEFAULT_LOOKBACK_DAYS - 1))
    if start > end:
        start, end = end, start
    if (end - start).days > MAX_LOOKBACK_DAYS:
        start = end - timedelta(days=MAX_LOOKBACK_DAYS)
    return start, end


def _words(*values: object) -> int:
    return sum(len(str(value or "").split()) for value in values)


def note_minutes(content: dict) -> int:
    """Reading time for one note, from its own words."""
    content = content if isinstance(content, dict) else {}
    total = _words(content.get("summary"), content.get("revision_summary"))
    total += _words(*(content.get("learning_objectives") or []))
    for section in content.get("sections") or []:
        if not isinstance(section, dict):
            continue
        total += _words(section.get("heading"), section.get("explanation"))
        total += _words(*(section.get("instructor_emphasis") or []))
        total += _words(*(section.get("common_misconceptions") or []))
        for item in section.get("definitions") or []:
            if isinstance(item, dict):
                total += _words(item.get("term"), item.get("definition"))
        for item in section.get("examples") or []:
            if isinstance(item, dict):
                total += _words(item.get("description"), item.get("illustration"))
    for item in content.get("questions_and_answers") or []:
        if isinstance(item, dict):
            total += _words(item.get("question"), item.get("answer"))
    return max(1, round(total / READING_WORDS_PER_MINUTE))


def _flatten(content: dict, key: str) -> list[str]:
    out: list[str] = []
    for section in (content or {}).get("sections") or []:
        if isinstance(section, dict):
            out.extend(str(item) for item in (section.get(key) or []) if str(item).strip())
    return out


def _counts(content: dict) -> dict:
    sections = [s for s in (content or {}).get("sections") or [] if isinstance(s, dict)]
    return {
        "sections": len(sections),
        "formulas": sum(len(s.get("formulas") or []) for s in sections),
        "diagrams": sum(1 for s in sections if s.get("diagram")),
        "examples": sum(len(s.get("examples") or []) for s in sections),
        "questions": len([q for q in (content or {}).get("questions_and_answers") or []
                          if isinstance(q, dict)]),
    }


def _steps(course_id: UUID, note_id: UUID, has_script: bool,
           card_count: int, questions: int) -> list[dict]:
    """The route through one missed lecture, in the order that works.

    Read it, hear it taught, then find out whether it stuck. A step that cannot be
    taken yet says so instead of being hidden, because "generate flashcards first" is
    useful information and a missing button is not.
    """
    return [
        {
            "action": "read",
            "label": "Read the notes",
            "detail": "The lecture as your teacher approved it.",
            "link": links.note(note_id),
            "ready": True,
        },
        {
            "action": "lecture",
            "label": "Have it explained aloud",
            "detail": ("The spoken lecture is already written, so this starts "
                       "immediately." if has_script else
                       "Takes a moment to write the first time you ask."),
            "link": links.note(note_id),
            "ready": True,
            "instant": has_script,
        },
        {
            "action": "flashcards",
            "label": (f"Review {card_count} flashcard{'s' if card_count != 1 else ''}"
                      if card_count else "Make flashcards from this lecture"),
            "detail": ("Already made for this lecture." if card_count else
                       "None exist for this lecture yet; the flashcards tab makes "
                       "them from the notes."),
            "link": links.flashcards(course_id),
            "ready": True,
            "instant": bool(card_count),
        },
        {
            "action": "check",
            "label": "Answer practice questions",
            "detail": (f"The notes carry {questions} question"
                       f"{'s' if questions != 1 else ''} to check yourself against."
                       if questions else
                       "Practice sets come from the course syllabus."),
            "link": links.practice(course_id),
            "ready": True,
            "instant": bool(questions),
        },
    ]


def build_catchup(course_id: UUID, lectures: list[dict], start: date,
                  end: date) -> dict:
    """Assemble the catch-up plan.

    `lectures` is one dict per lecture taught in the window, in teaching order, each
    carrying `title`, `taught_on`, `note_id`, `content`, `has_script` and `card_count`.
    Reading the database is the caller's job; this decides what to say about it.
    """
    missed: list[dict] = []
    for item in lectures:
        content = item.get("content") or {}
        minutes = note_minutes(content)
        missed.append({
            "lecture": item["title"],
            "taught_on": item["taught_on"],
            "note_id": str(item["note_id"]),
            "summary": str(content.get("summary") or "").strip() or None,
            # The teacher's own closing line, where the note has one: the shortest
            # honest description of a lecture is usually the one they wrote.
            "recap": str(content.get("revision_summary") or "").strip() or None,
            "objectives": [str(o) for o in (content.get("learning_objectives") or [])],
            "headings": [str(s.get("heading") or "") for s in content.get("sections") or []
                         if isinstance(s, dict) and s.get("heading")],
            # Pulled to the top on purpose. In the room these are the things the
            # lecturer would have said twice; reading them is most of the value of
            # having been there.
            "stressed": _flatten(content, "instructor_emphasis"),
            "misconceptions": _flatten(content, "common_misconceptions"),
            "counts": _counts(content),
            "reading_minutes": minutes,
            "has_script": bool(item.get("has_script")),
            "flashcards": int(item.get("card_count") or 0),
            "steps": _steps(course_id, item["note_id"], bool(item.get("has_script")),
                            int(item.get("card_count") or 0),
                            _counts(content)["questions"]),
        })

    total_minutes = sum(item["reading_minutes"] for item in missed)
    return {
        "course_id": str(course_id),
        "window": {"from": start.isoformat(), "to": end.isoformat(),
                   "days": (end - start).days + 1},
        "lectures": missed,
        "totals": {
            "lectures": len(missed),
            "reading_minutes": total_minutes,
            "formulas": sum(item["counts"]["formulas"] for item in missed),
            "stressed": sum(len(item["stressed"]) for item in missed),
            "misconceptions": sum(len(item["misconceptions"]) for item in missed),
        },
        # Said plainly, because the whole design rests on it. The dates came from the
        # student; nothing here is a claim about whether they attended.
        "basis": (
            "These are the lectures taught between the dates you gave. Minutes is a "
            "measured reading time for your teacher's notes, so you can tell whether "
            "this fits the time you have."
        ),
    }


def lecture_payload(lecture, note, has_script: bool, card_count: int) -> dict:
    """Shape one database row for `build_catchup`."""
    taught = lecture.created_at
    if isinstance(taught, datetime):
        taught = taught.date()
    return {
        "title": note.title or lecture.title or "Untitled lecture",
        "taught_on": taught.isoformat() if taught else None,
        "note_id": note.id,
        "content": note.content or {},
        "has_script": has_script,
        "card_count": card_count,
    }
