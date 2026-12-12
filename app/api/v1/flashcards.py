from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.database.dependencies.auth import get_current_user
from app.database.dependencies.database import get_db
from app.models.user import User
from app.schemas.flashcard import (
    CardContent, CardCreate, CardDeck, CardState, DeckCreate, DeckList, DeckSummary,
    DeckUpdate, FileCards, FiledCards, FlashcardResponse, GenerateCards, ReviewRequest,
    ReviewResponse, RevisionQueue, SchedulePreview,
)
from app.services.flashcard_revision import grade_for
from app.services.flashcard_service import FlashcardService
from app.core.ai_allowance import spend_ai_allowance

router = APIRouter(prefix="/flashcards", tags=["Flashcards"])


@router.get("", response_model=CardDeck)
def deck(course_id: UUID, due_only: bool = False, topic_id: UUID | None = None,
         lecture_id: UUID | None = None, deck_id: UUID | None = None,
         unfiled: bool = False, state: CardState | None = None,
         offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=100),
         db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return FlashcardService(db, user).deck(course_id, due_only, offset, limit, topic_id,
                                           lecture_id, deck_id, state, unfiled)


@router.get("/queue", response_model=RevisionQueue)
def queue(course_id: UUID, timezone: str = Query("UTC", min_length=1, max_length=80),
          db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """What is waiting to be reviewed, and the streak this student actually has.

    Every figure comes from their own cards and recorded reviews. With nothing reviewed
    the streak is zero and says so.
    """
    return FlashcardService(db, user).queue(course_id, timezone)


# --- Decks ----------------------------------------------------------------------------

@router.get("/decks", response_model=DeckList)
def decks(course_id: UUID, db: Session = Depends(get_db),
          user: User = Depends(get_current_user)):
    """This student's own decks, plus the cards they have not filed into one."""
    return FlashcardService(db, user).list_decks(course_id)


@router.post("/decks", response_model=DeckSummary, status_code=201)
def create_deck(body: DeckCreate, db: Session = Depends(get_db),
                user: User = Depends(get_current_user)):
    created = FlashcardService(db, user).create_deck(body)
    return DeckSummary(id=created.id, course_id=created.course_id, name=created.name,
                       description=created.description, cards=0, due=0, states={},
                       created_at=created.created_at)


@router.patch("/decks/{deck_id}", response_model=DeckSummary)
def rename_deck(deck_id: UUID, body: DeckUpdate, db: Session = Depends(get_db),
                user: User = Depends(get_current_user)):
    updated = FlashcardService(db, user).update_deck(deck_id, body)
    return DeckSummary(id=updated.id, course_id=updated.course_id, name=updated.name,
                       description=updated.description, cards=0, due=0, states={},
                       created_at=updated.created_at)


@router.delete("/decks/{deck_id}", status_code=204)
def delete_deck(deck_id: UUID, db: Session = Depends(get_db),
                user: User = Depends(get_current_user)):
    """Delete the grouping. The cards become unfiled with their schedules untouched."""
    FlashcardService(db, user).remove_deck(deck_id)


@router.post("/file", response_model=FiledCards)
def file_cards(body: FileCards, db: Session = Depends(get_db),
               user: User = Depends(get_current_user)):
    """Move cards into a deck, or out of every deck. Scheduling is not touched."""
    return FlashcardService(db, user).file_cards(body)


# --- Cards ----------------------------------------------------------------------------

@router.post("", response_model=FlashcardResponse, status_code=201)
def create(body: CardCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return FlashcardService(db, user).create(body)


@router.post("/generate", dependencies=[Depends(spend_ai_allowance)], response_model=list[FlashcardResponse], status_code=201)
def generate(body: GenerateCards, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return FlashcardService(db, user).generate(body)


@router.put("/{card_id}", response_model=FlashcardResponse)
def update(card_id: UUID, body: CardContent,
           db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return FlashcardService(db, user).update(card_id, body)


@router.delete("/{card_id}", status_code=204)
def delete(card_id: UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    FlashcardService(db, user).remove(card_id)


@router.get("/{card_id}/schedule", response_model=SchedulePreview)
def schedule(card_id: UUID, db: Session = Depends(get_db),
             user: User = Depends(get_current_user)):
    """What each grade would do to this card, worked out by the real scheduler."""
    return FlashcardService(db, user).schedule_preview(card_id)


@router.post("/{card_id}/reviews", response_model=FlashcardResponse)
def review(card_id: UUID, body: ReviewRequest,
           db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Record a recall, as a grade or as the raw rating the scheduler has always taken."""
    return FlashcardService(db, user).review(card_id, body)


@router.get("/{card_id}/reviews", response_model=list[ReviewResponse])
def history(card_id: UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    rows = FlashcardService(db, user).history(card_id)
    return [
        ReviewResponse.model_validate(row).model_copy(
            update={"grade": grade_for(row.rating)})
        for row in rows
    ]
