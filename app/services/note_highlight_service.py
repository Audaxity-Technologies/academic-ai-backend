"""Marking passages of a note, and reading your own marks back.

Every function here takes the asking user and filters on them. A highlight is one
student's reading of a note, not classroom material: there is no route that lists
another student's marks, and no teacher view of them, because a student who thinks
their teacher can see what they found confusing will stop marking what they find
confusing.

Two rules the rest of the module exists to keep:

**A highlight cannot point at an element the note does not have.** The anchor is
checked against `anchor_targets`, the same single definition a lecture beat is
validated against, so the two cannot drift apart.

**A highlight that no longer matches is reported, never moved.** The note can be
edited after it is marked. `drifted` says so by comparing the note's revision, and
the page re-checks the quote itself before drawing anything, so the worst case is a
highlight shown in the list and not on the page — rather than one drawn over whatever
sentence now occupies those offsets.
"""
import logging
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.lecture import Lecture
from app.models.note import Note
from app.models.note_highlight import (
    HIGHLIGHT_KINDS, IMPORTANT, MAX_PER_NOTE, MAX_QUOTE, NoteHighlight,
)
from app.models.user import User
from app.services.lecture_script_service import anchor_targets
from app.services.material_access import authorize_note
from app.services.note_service import NoteService

logger = logging.getLogger(__name__)


def readable_note(db: Session, user: User, note_id: UUID) -> Note:
    """The note, if this user may read it. The same check the note routes make."""
    note = NoteService(db).get_note(note_id)
    if note is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Note not found")
    return authorize_note(db, user, note)


def course_of(db: Session, note: Note) -> UUID | None:
    lecture = db.get(Lecture, note.lecture_id)
    return getattr(lecture, "course_id", None) if lecture is not None else None


def checked_anchor(note: Note, anchor: str) -> str:
    """The anchor, if this note actually has it.

    Reusing `anchor_targets` rather than parsing the string keeps one definition of
    what an anchor means: if a note gains an element, highlights and lectures can
    both point at it the same day.

    The target must also have text in it. `anchor_targets` answers "what could a
    lecture talk about", and it lists `title` and `summary` for every note, empty or
    not — which is right for a lecture and wrong here, because a highlight is a
    passage and an empty element has no passage to mark.
    """
    content = note.content if isinstance(note.content, dict) else {}
    targets = anchor_targets(content)
    if anchor not in targets or not str(targets[anchor]).strip():
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "That part of the notes does not exist, so it cannot be highlighted.")
    return anchor


def create(db: Session, user: User, note_id: UUID, anchor: str, start: int, end: int,
           quote: str, kind: str = IMPORTANT,
           note_text: str | None = None) -> NoteHighlight:
    note = readable_note(db, user, note_id)
    anchor = checked_anchor(note, anchor)

    quote = (quote or "").strip()
    if not quote:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            "There is nothing selected to highlight.")
    if len(quote) > MAX_QUOTE:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"That is longer than one passage ({MAX_QUOTE} characters). Highlight "
            "the part that matters.")
    if end <= start or start < 0:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            "That selection does not describe a passage.")
    if kind not in HIGHLIGHT_KINDS:
        kind = IMPORTANT

    held = db.scalar(select(func.count()).select_from(NoteHighlight).where(
        NoteHighlight.user_id == user.id, NoteHighlight.note_id == note.id))
    if (held or 0) >= MAX_PER_NOTE:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"You have {MAX_PER_NOTE} highlights on these notes already. Remove one "
            "before adding another.")

    highlight = NoteHighlight(
        user_id=user.id, note_id=note.id, course_id=course_of(db, note),
        anchor=anchor, start_offset=int(start), end_offset=int(end), quote=quote,
        kind=kind, note=(note_text or "").strip() or None,
        note_revision=note.updated_at,
    )
    db.add(highlight)
    db.commit()
    db.refresh(highlight)
    return highlight


def owned(db: Session, user: User, highlight_id: UUID) -> NoteHighlight:
    """One highlight, if it is this student's.

    Filtered on the owner in the query rather than fetched and then compared, so a
    highlight belonging to someone else is indistinguishable from one that does not
    exist — which is what it should be.
    """
    highlight = db.scalar(select(NoteHighlight).where(
        NoteHighlight.id == highlight_id, NoteHighlight.user_id == user.id))
    if highlight is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Highlight not found")
    return highlight


def update(db: Session, user: User, highlight_id: UUID, kind: str | None = None,
           note_text: str | None = None) -> NoteHighlight:
    """Change the student's own words or the mark. Never the passage itself.

    Re-selecting is a new highlight: letting the text move while the record stays
    would make `quote` stop meaning "what was marked".
    """
    highlight = owned(db, user, highlight_id)
    if kind is not None and kind in HIGHLIGHT_KINDS:
        highlight.kind = kind
    if note_text is not None:
        highlight.note = note_text.strip() or None
    db.commit()
    db.refresh(highlight)
    return highlight


def remove(db: Session, user: User, highlight_id: UUID) -> None:
    db.delete(owned(db, user, highlight_id))
    db.commit()


def for_note(db: Session, user: User, note_id: UUID) -> list[NoteHighlight]:
    """This student's highlights on this note, in the order they appear on the page.

    The note is authorized first, so a student who has left the course or whose note
    was withdrawn gets nothing back even though the rows are still here.
    """
    readable_note(db, user, note_id)
    return list(db.scalars(
        select(NoteHighlight)
        .where(NoteHighlight.user_id == user.id, NoteHighlight.note_id == note_id)
        .order_by(NoteHighlight.anchor, NoteHighlight.start_offset)))


def describe(highlight: NoteHighlight, note: Note | None = None) -> dict:
    """One highlight, and whether the notes have moved under it."""
    drifted = False
    if note is not None and highlight.note_revision and note.updated_at:
        drifted = note.updated_at > highlight.note_revision
    return {
        "id": highlight.id,
        "note_id": highlight.note_id,
        "course_id": highlight.course_id,
        "anchor": highlight.anchor,
        "start_offset": highlight.start_offset,
        "end_offset": highlight.end_offset,
        "quote": highlight.quote,
        "kind": highlight.kind,
        "note": highlight.note,
        # True when the note was edited after this was marked. The page checks the
        # quote itself as well; this is what lets it say *why* it did not match.
        "drifted": drifted,
        "created_at": highlight.created_at,
    }
