"""Pictures in lecture notes: suggested from Wikimedia, chosen by the teacher."""
from collections import OrderedDict
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import update
from sqlalchemy.orm import Session

from app.database.dependencies.auth import get_current_user
from app.database.dependencies.database import get_db
from app.models.note import Note
from app.models.user import User
from app.schemas.note import NotePicture
from app.services import note_pictures
from app.services.material_access import authorize_note
from app.services.note_service import NoteService

router = APIRouter(prefix="/notes", tags=["Note pictures"])
UNREACHABLE = "Wikipedia did not answer just now. Your notes are unchanged; try again in a minute."


# Suggestions for the same words do not change from one click to the next, and asking
# again would spend Wikimedia's patience. Holds public data only.
_seen: OrderedDict[tuple, list[dict]] = OrderedDict()
_SEEN_LIMIT = 100


class SectionPictures(BaseModel):
    section: int
    heading: str
    pictures: list[NotePicture]


class PictureChoice(BaseModel):
    section: int = Field(ge=0, le=200)
    file: str = Field(pattern=r"^File:", max_length=300)
    article: str | None = Field(None, max_length=200)


class PictureChoices(BaseModel):
    pictures: list[PictureChoice] = Field(max_length=60)


@router.get("/{note_id}/pictures/suggestions", response_model=list[SectionPictures])
def suggestions(note_id: UUID, section: int | None = Query(None, ge=0, le=200),
                term: str | None = Query(None, min_length=3, max_length=80),
                db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Free pictures that may fit each section. For the course's teacher only.

    `section` with `term` looks up the teacher's own word for one section.
    """
    note = authorize_note(db, user, NoteService(db).get_note(note_id), write=True)
    key = (note.id, note.updated_at, section, (term or "").strip().lower())
    if key in _seen:
        return _seen[key]
    content = note.content
    # The slow part is a public web service; do not hold a database connection for it.
    db.rollback()
    try:
        found = note_pictures.suggest(content, section=section, query=(term or "").strip() or None)
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(502, UNREACHABLE) from exc
    _seen[key] = found
    if len(_seen) > _SEEN_LIMIT:
        _seen.popitem(last=False)
    return found


@router.put("/{note_id}/pictures", response_model=list[SectionPictures])
def choose(note_id: UUID, body: PictureChoices, db: Session = Depends(get_db),
           user: User = Depends(get_current_user)):
    """Replace the note's pictures with exactly these. An empty list removes them all."""
    note = authorize_note(db, user, NoteService(db).get_note(note_id), write=True)
    sections = (note.content or {}).get("sections") or []
    if any(choice.section >= len(sections) for choice in body.pictures):
        raise HTTPException(422, "That section is no longer in these notes. Reload and try again.")
    try:
        known = note_pictures.confirmed({c.file: c.article for c in body.pictures})
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(502, UNREACHABLE) from exc
    chosen: dict[int, list[dict]] = {}
    for choice in body.pictures:
        picture = known.get(choice.file)
        if picture is None:
            raise HTTPException(422, f"“{choice.file[5:]}” is not available under a free licence.")
        group = chosen.setdefault(choice.section, [])
        if picture not in group:
            group.append(picture)
    if any(len(group) > note_pictures.MAX_SAVED for group in chosen.values()):
        raise HTTPException(422, f"Choose up to {note_pictures.MAX_SAVED} pictures for a section.")
    content = note_pictures.with_pictures(note.content, chosen)
    # `updated_at` is left alone on purpose. The words did not change, and moving it
    # would mark the spoken lecture and the search index as out of date, which costs
    # a paid regeneration for a picture.
    db.execute(update(Note).where(Note.id == note.id)
               .values(content=content, updated_at=Note.updated_at))
    db.commit()
    return [{"section": i, "heading": str(sections[i].get("heading") or ""), "pictures": group}
            for i, group in sorted(chosen.items())]
