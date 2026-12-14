"""A student's own highlights on a set of notes.

Every route is scoped to the asking student. There is deliberately no route that
lists another student's highlights and no teacher view of them: what a student marks
as "I am not sure about this" is their own reading, and a student who believes it is
visible to their teacher will stop marking it honestly.
"""
from uuid import UUID

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from typing import Annotated, Literal

from app.database.dependencies.auth import get_current_user
from app.database.dependencies.database import get_db
from app.models.note_highlight import MAX_QUOTE
from app.models.user import User
from app.services import note_highlight_service as highlights

router = APIRouter(prefix="/notes", tags=["Highlights"])

HighlightKind = Literal["important", "unsure", "exam"]


class NewHighlight(BaseModel):
    """A passage the student selected, in the renderer's own coordinates."""

    anchor: Annotated[str, Field(min_length=1, max_length=80)]
    start_offset: int = Field(ge=0)
    end_offset: int = Field(gt=0)
    quote: Annotated[str, Field(min_length=1, max_length=MAX_QUOTE)]
    kind: HighlightKind = "important"
    note: Annotated[str | None, Field(max_length=2000)] = None


class EditHighlight(BaseModel):
    """What may be changed afterwards: the mark and the student's own words.

    Not the passage. Re-selecting is a new highlight, so that `quote` never stops
    meaning "the words that were marked".
    """

    kind: HighlightKind | None = None
    note: Annotated[str | None, Field(max_length=2000)] = None


@router.get("/{note_id}/highlights")
def list_highlights(note_id: UUID, db: Session = Depends(get_db),
                    user: User = Depends(get_current_user)):
    """Your own highlights on these notes, in the order they appear on the page."""
    note = highlights.readable_note(db, user, note_id)
    return {
        "note_id": note_id,
        "items": [highlights.describe(item, note)
                  for item in highlights.for_note(db, user, note_id)],
    }


@router.post("/{note_id}/highlights", status_code=status.HTTP_201_CREATED)
def add_highlight(note_id: UUID, body: NewHighlight,
                  db: Session = Depends(get_db),
                  user: User = Depends(get_current_user)):
    """Mark a passage. The anchor is checked against the note's own structure."""
    highlight = highlights.create(
        db, user, note_id, body.anchor, body.start_offset, body.end_offset,
        body.quote, body.kind, body.note)
    return highlights.describe(highlight)


@router.patch("/highlights/{highlight_id}")
def edit_highlight(highlight_id: UUID, body: EditHighlight,
                   db: Session = Depends(get_db),
                   user: User = Depends(get_current_user)):
    return highlights.describe(
        highlights.update(db, user, highlight_id, body.kind, body.note))


@router.delete("/highlights/{highlight_id}",
               status_code=status.HTTP_204_NO_CONTENT)
def delete_highlight(highlight_id: UUID, db: Session = Depends(get_db),
                     user: User = Depends(get_current_user)):
    highlights.remove(db, user, highlight_id)
