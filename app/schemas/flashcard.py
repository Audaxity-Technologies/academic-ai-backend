from datetime import UTC, date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    AfterValidator, BaseModel, ConfigDict, Field, StringConstraints,
    field_validator, model_validator,
)

UtcTimestamp = Annotated[datetime, AfterValidator(lambda value: value.astimezone(UTC))]
CardKind = Literal["question_answer", "definition", "formula", "concept", "cloze"]
CardState = Literal["new", "learning", "young", "mature", "relearning"]
ReviewGrade = Literal["again", "hard", "good", "easy"]
DeckName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
DeckNote = Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)]
FrontText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
BackText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=3000)]


class CardContent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: CardKind
    front: FrontText
    back: BackText

    @model_validator(mode="after")
    def check_cloze(self):
        if self.kind == "cloze" and "___" not in self.front:
            raise ValueError("A cloze prompt needs a blank written as ___")
        return self


class CardCreate(CardContent):
    course_id: UUID
    topic_id: UUID | None = None


# What a model calls each kind when it is not told the exact strings. Only on the
# generated card, never on one a person creates: a human picks from a list and a typo
# there should be a visible error, not a silent reinterpretation.
KIND_ALIASES = {
    "qa": "question_answer", "q_a": "question_answer", "q&a": "question_answer",
    "question-answer": "question_answer", "questionanswer": "question_answer",
    "question": "question_answer", "basic": "question_answer",
    "def": "definition", "term": "definition", "vocabulary": "definition",
    "equation": "formula", "formulae": "formula", "math": "formula",
    "conceptual": "concept", "idea": "concept",
    "fill_blank": "cloze", "fill-in-the-blank": "cloze", "fill_in_the_blank": "cloze",
    "blank": "cloze", "fill": "cloze",
}


class GeneratedCard(CardContent):
    evidence: Annotated[str, StringConstraints(strip_whitespace=True, min_length=8, max_length=1000)]

    @field_validator("kind", mode="before")
    @classmethod
    def _coerce_kind(cls, value):
        """Accept the obvious synonyms for a card kind.

        The model returned `"qa"` and the whole batch was rejected, so a student who
        asked for flashcards got a 502 and no explanation. The kind is presentation —
        it decides how the card is shown — so reading a synonym is safe. The
        `evidence` field next to it is deliberately NOT forgiving: that one is what
        stops a card asserting something the notes never said.
        """
        if not isinstance(value, str):
            return value
        key = value.strip().casefold().replace(" ", "_")
        return KIND_ALIASES.get(key, KIND_ALIASES.get(key.replace("_", ""), key))


class GeneratedCards(BaseModel):
    cards: list[GeneratedCard] = Field(min_length=1, max_length=10)


class GenerateCards(BaseModel):
    course_id: UUID
    topic_id: UUID | None = None
    lecture_id: UUID | None = None
    kind: CardKind = "question_answer"
    count: int = Field(default=5, ge=1, le=10)

    @model_validator(mode="after")
    def check_source(self):
        if self.topic_id is None and self.lecture_id is None:
            raise ValueError("Choose a syllabus topic or an approved lecture")
        return self


class FlashcardResponse(CardContent):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    course_id: UUID
    topic_id: UUID | None
    # Where the card's topic stands in the active syllabus version. The card keeps its
    # original topic, so earlier practice is preserved rather than rewritten.
    syllabus_status: Literal["current", "superseded", "retired", "manual"] | None = None
    current_topic_id: UUID | None = None
    lecture_id: UUID | None
    origin: Literal["manual", "lecture", "syllabus"]
    due_at: UtcTimestamp
    interval_days: int
    repetitions: int
    review_count: int
    deck_id: UUID | None = None
    # Derived from the card's own schedule, never stored beside it.
    state: CardState | None = None
    due: bool | None = None
    overdue_days: float | None = None
    ease_factor: float | None = None


class ReviewRequest(BaseModel):
    """How the recall went.

    Either a `grade` — the Again / Hard / Good / Easy a student actually
    sees — or the raw 0-5 `rating` the scheduler has always taken. Exactly one of
    them, so a client that was sending ratings keeps working and a new one need
    not know SM-2 numbering.
    """

    model_config = ConfigDict(extra="forbid")
    rating: int | None = Field(default=None, ge=0, le=5, strict=True)
    grade: ReviewGrade | None = None
    review_count: int = Field(ge=0, strict=True)

    @model_validator(mode="after")
    def one_way_of_saying_it(self):
        if (self.rating is None) == (self.grade is None):
            raise ValueError("Give either a grade or a rating, not both")
        return self

    def resolved_rating(self) -> int:
        from app.services.flashcard_revision import rating_for

        return self.rating if self.rating is not None else rating_for(self.grade)


class ReviewResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    sequence: int
    rating: int
    # The grade this rating stands for, where one does. Older reviews recorded a raw
    # rating with no exact grade, and that is reported as unknown rather than rounded.
    grade: ReviewGrade | None = None
    reviewed_at: UtcTimestamp
    due_at: UtcTimestamp
    interval_days: int


class CardDeck(BaseModel):
    cards: list[FlashcardResponse]
    total: int
    due_count: int
    priority_topic_ids: list[UUID]



# --- Decks, grades and the revision queue ---------------------------------------------



class DeckCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    course_id: UUID
    name: DeckName
    description: DeckNote | None = None


class DeckUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: DeckName | None = None
    description: DeckNote | None = None


class DeckSummary(BaseModel):
    """A deck, or the unfiled pile, with what is in it and what is due."""

    # None is the unfiled pile, which is not a deck and does not pretend to be one.
    id: UUID | None
    course_id: UUID
    name: str
    description: str | None
    cards: int
    due: int
    states: dict[str, int]
    created_at: datetime | None = None


class DeckList(BaseModel):
    decks: list[DeckSummary]
    unfiled: DeckSummary
    total_cards: int


class FileCards(BaseModel):
    """Move cards into a deck, or out of every deck with a null `deck_id`."""

    model_config = ConfigDict(extra="forbid")
    card_ids: list[UUID] = Field(min_length=1, max_length=200)
    deck_id: UUID | None = None


class FiledCards(BaseModel):
    moved: int
    deck_id: UUID | None


class GradePreview(BaseModel):
    interval_days: int
    due_at: UtcTimestamp
    # True when this grade sends the card back to the start of its streak.
    resets_progress: bool


class SchedulePreview(BaseModel):
    """What each grade would do, worked out by the scheduler itself."""

    again: GradePreview
    hard: GradePreview
    good: GradePreview
    easy: GradePreview


class ReviewStreak(BaseModel):
    """Counted from recorded reviews only. Zero when nothing has been reviewed."""

    current: int
    longest: int
    last_review_on: date | None
    active_today: bool


class DeckDue(BaseModel):
    deck_id: UUID | None
    name: str
    due: int


class RevisionQueue(BaseModel):
    course_id: UUID
    timezone: str
    generated_at: datetime
    due: int
    due_today: int
    overdue: int
    total: int
    states: dict[str, int]
    streak: ReviewStreak
    due_by_deck: list[DeckDue]
