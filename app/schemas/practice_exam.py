from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints, model_validator

Difficulty = Literal["easy", "medium", "hard"]
# "adaptive" is a request, not a stored value: the service resolves it per topic from the
# student's mastery and stores the difficulty it actually chose.
RequestedDifficulty = Literal["easy", "medium", "hard", "adaptive"]
QuestionKind = Literal[
    "single_choice", "multiple_select", "true_false", "numeric", "fill_blank",
    "short_answer", "long_answer",
]
PracticeMode = Literal["topics", "unit", "weak_topics", "mixed", "full_syllabus"]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
LongText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
ResponseText = Annotated[str, StringConstraints(max_length=4000)]


class ExamCreate(BaseModel):
    """Create a practice set.

    `topic_ids` stays required for the original behaviour of choosing topics by hand.
    Every other field is optional with its previous default, so a request that worked
    before still works.
    """

    course_id: UUID
    topic_ids: list[UUID] = Field(default_factory=list, max_length=12)
    difficulty: RequestedDifficulty = "medium"
    count: int = Field(default=5, ge=1, le=15)
    duration_minutes: int | None = Field(default=None, ge=1, le=180)
    # How the topics are chosen. "topics" means the ones named above, which is what
    # every existing caller does.
    mode: PracticeMode = "topics"
    unit_id: UUID | None = None
    # Which question kinds to ask for. Empty means single choice only, as before.
    kinds: list[QuestionKind] = Field(default_factory=list, max_length=7)

    @model_validator(mode="after")
    def topics_match_mode(self):
        if self.mode == "topics" and not self.topic_ids:
            raise ValueError("Choose at least one topic, or pick a different mode")
        if self.mode == "unit" and self.unit_id is None:
            raise ValueError("Choose a unit")
        if len(set(self.topic_ids)) != len(self.topic_ids):
            raise ValueError("Choose each topic once")
        return self


class ExamQuestion(BaseModel):
    """A question as the student sees it: no answer, no marking scheme.

    `options` was fixed at four. It now admits two to six, so a true-or-false question
    is the same shape, and a four-option question is unchanged.
    """

    topic_id: UUID
    prompt: LongText
    options: list[ShortText] = Field(default_factory=list, max_length=6)
    kind: QuestionKind = "single_choice"
    difficulty: Difficulty | None = None

    @model_validator(mode="after")
    def shape_matches_kind(self):
        if self.kind in ("single_choice", "multiple_select", "true_false"):
            if len(self.options) < 2:
                raise ValueError("A choice question needs at least two options")
            if len({option.casefold() for option in self.options}) != len(self.options):
                raise ValueError("Question options must be distinct")
        return self


class GeneratedQuestion(ExamQuestion):
    """A question as the model returns it, with everything needed to mark and explain."""

    explanation: LongText
    source_numbers: list[int] = Field(default_factory=list, max_length=5)
    # Single choice and true or false.
    correct_index: int | None = Field(default=None, ge=0, le=5)
    # Multiple select.
    correct_indexes: list[int] = Field(default_factory=list, max_length=6)
    # Numeric.
    correct_value: float | None = None
    tolerance: float | None = Field(default=None, ge=0)
    unit_label: Annotated[str, StringConstraints(max_length=40)] | None = None
    # Fill in the blank.
    accepted: list[ShortText] = Field(default_factory=list, max_length=6)
    # Open response: compared against, never scored from.
    model_answer: LongText | None = None
    rubric_points: list[ShortText] = Field(default_factory=list, max_length=8)
    # Why each wrong option is wrong, keyed by option index as a string.
    option_notes: dict[str, ShortText] = Field(default_factory=dict)
    related_concept: ShortText | None = None

    @model_validator(mode="after")
    def marking_scheme_matches_kind(self):
        count = len(self.options)
        if self.kind in ("single_choice", "true_false"):
            if self.correct_index is None or self.correct_index >= count:
                raise ValueError("A choice question needs a valid correct_index")
        elif self.kind == "multiple_select":
            if not self.correct_indexes or any(index >= count
                                               for index in self.correct_indexes):
                raise ValueError("A multiple-select question needs valid correct_indexes")
            if len(set(self.correct_indexes)) != len(self.correct_indexes):
                raise ValueError("Name each correct option once")
        elif self.kind == "numeric":
            if self.correct_value is None:
                raise ValueError("A numeric question needs a correct_value")
        elif self.kind == "fill_blank":
            if not self.accepted:
                raise ValueError("A fill-in-the-blank question needs accepted answers")
        elif self.model_answer is None or not self.rubric_points:
            # An open response is only useful if there is something to compare against.
            raise ValueError("An open-response question needs a model answer and rubric")
        if any(not key.isdigit() or int(key) >= count for key in self.option_notes):
            raise ValueError("option_notes must be keyed by option index")
        return self


class GeneratedExam(BaseModel):
    questions: list[GeneratedQuestion] = Field(min_length=1, max_length=15)


class ExamAnswer(BaseModel):
    """One response. Every field is optional, so an older client still validates."""

    choice: int | None = Field(default=None, ge=0, le=5)
    selected: list[int] | None = Field(default=None, max_length=6)
    value: float | None = None
    text: ResponseText | None = None
    # The student's own read of an open response, which is not a mark.
    self_rating: int | None = Field(default=None, ge=1, le=4)
    seconds: int = Field(default=0, ge=0, le=86400)


class ExamSubmission(BaseModel):
    answers: list[ExamAnswer] = Field(min_length=1, max_length=15)


class RubricPoint(BaseModel):
    point: str
    # Word overlap with the student's wording. A prompt to re-read, not a mark.
    mentioned: bool
    matched_words: int


class ExamFeedback(ExamAnswer):
    """What happened to one answer.

    `correct` is `None` and `graded` is `False` for an open response: nobody marked it,
    which is not the same as getting it wrong.
    """

    kind: QuestionKind = "single_choice"
    difficulty: Difficulty | None = None
    graded: bool = True
    correct: bool | None = None
    correct_index: int | None = None
    explanation: str
    lecture_ids: list[UUID]
    # The right answer in words, so a review screen need not re-derive it.
    expected: str | None = None
    why_wrong: str | None = None
    related_concept: str | None = None
    model_answer: str | None = None
    rubric: list[RubricPoint] | None = None


class ExamResult(BaseModel):
    """`total` counts the questions that were marked, never the open responses."""

    score: int
    total: int
    submitted_at: datetime
    late: bool
    feedback: list[ExamFeedback]
    unanswered: int = 0
    open_responses: int = 0
    answered_open_responses: int = 0


class ExamSummary(BaseModel):
    id: UUID
    course_id: UUID
    difficulty: Difficulty
    duration_minutes: int | None
    created_at: datetime
    score: int | None
    total: int
    mode: PracticeMode = "topics"
    kinds: list[QuestionKind] = Field(default_factory=list)
    submitted: bool = False


class ExamDetail(ExamSummary):
    questions: list[ExamQuestion]
    result: ExamResult | None


class ExamTopic(BaseModel):
    id: UUID
    title: str
    unit: str | None
    unit_id: UUID | None = None


class SelfRating(BaseModel):
    """A student's own read of their open response, recorded as theirs."""

    question_index: int = Field(ge=0, le=14)
    self_rating: int = Field(ge=1, le=4)


class PracticePlanTopic(BaseModel):
    topic_id: UUID
    title: str
    unit: str | None
    # The difficulty chosen for this topic, and the evidence that chose it.
    difficulty: Difficulty
    reason: str
    category: str | None = None
    estimated_mastery: float | None = None
    confidence: float | None = None


class PracticePlan(BaseModel):
    """What a mode would ask about, and why, before anything is generated."""

    course_id: UUID
    mode: PracticeMode
    requested_difficulty: RequestedDifficulty
    adaptive: bool
    topics: list[PracticePlanTopic]
    kinds: list[QuestionKind]
    notes: list[str]
