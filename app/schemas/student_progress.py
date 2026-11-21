from datetime import date
from typing import Literal
from uuid import UUID

from pydantic import BaseModel

from app.ai.syllabus.alignment import CoverageStatus

MasteryLevel = Literal["mastered", "developing", "struggling", "unassessed"]
TopicStanding = Literal["current", "superseded", "retired", "manual"]
RevisionAction = Literal["practice_quiz", "flashcards", "past_papers", "review_notes"]


class TeachingStats(BaseModel):
    """What the lectures covered. Independent of any individual student's performance."""
    total_topics: int
    covered: int
    partially_covered: int
    mentioned: int
    not_covered: int
    coverage_percentage: float


class MasteryStats(BaseModel):
    """What the student has demonstrated. Never inferred from teaching coverage."""
    total_topics: int
    mastered: int
    developing: int
    struggling: int
    unassessed: int
    assessed_topics: int


class CourseMasteryStats(MasteryStats):
    quiz_accuracy: float | None = None
    recall_accuracy: float | None = None
    answered: int
    reviews: int


class TopicProgressDetail(BaseModel):
    topic_id: UUID
    title: str
    number: str | None
    parent_id: UUID | None
    coverage_status: CoverageStatus
    taught: bool
    coverage_needs_review: bool
    mastery_level: MasteryLevel
    mastery_score: float | None
    answered: int
    correct: int
    incorrect: int
    unanswered: int
    reviews: int
    successful_recalls: int
    lapses: int
    cards: int
    overdue_cards: int
    paper_questions: int
    # Open responses are practised, never marked, and never part of mastery.
    open_responses: int = 0
    includes_superseded_work: bool


class UnitProgressDetail(BaseModel):
    id: UUID | None
    title: str
    teaching: TeachingStats
    mastery: MasteryStats
    topics: list[TopicProgressDetail]


class StudentProgressResponse(BaseModel):
    course_id: UUID
    syllabus_document_id: UUID | None
    teaching: TeachingStats
    mastery: CourseMasteryStats
    units: list[UnitProgressDetail]


class Deadline(BaseModel):
    goal_id: UUID
    title: str
    kind: str
    deadline: date
    days_remaining: int


class Recommendation(BaseModel):
    topic_id: UUID
    title: str
    unit_id: UUID | None
    unit_title: str
    coverage_status: CoverageStatus
    taught: bool
    mastery_level: MasteryLevel
    mastery_score: float | None
    paper_questions: int
    overdue_cards: int
    incorrect_answers: int
    lapses: int
    priority: float
    reasons: list[str]
    suggested_actions: list[RevisionAction]


class RevisionPlanResponse(BaseModel):
    course_id: UUID
    syllabus_document_id: UUID | None
    next_deadline: Deadline | None
    teaching: TeachingStats
    mastery: CourseMasteryStats
    recommendations: list[Recommendation]
    waiting_for_lecture: list[Recommendation]


class ContinuityItem(BaseModel):
    topic_id: UUID
    title: str
    status: TopicStanding
    current_topic_id: UUID | None
    current_title: str | None
    flashcards: int
    practice_questions: int
    paper_questions: int
    plan_targets: int


class ContinuityResponse(BaseModel):
    course_id: UUID
    syllabus_document_id: UUID | None
    topics_with_work: int
    current: int
    superseded: int
    retired: int
    manual: int
    items: list[ContinuityItem]
