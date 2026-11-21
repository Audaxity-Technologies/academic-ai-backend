"""Response shapes for student mastery and teacher aggregates.

Teaching coverage and student mastery are separate objects in every response here. No
field combines them, and no endpoint returns a single number that mixes what was taught
with what was understood.
"""
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel

from app.ai.syllabus.alignment import CoverageStatus

MasteryCategory = Literal[
    "not_assessed", "insufficient_evidence", "learning", "developing", "proficient",
    "strong",
]
MappingProvenance = Literal[
    "quiz_metadata", "teacher_assigned", "ai_generated", "teacher_approved",
]
MappingStatus = Literal["authoritative", "provisional", "rejected"]
QuestionState = Literal["authoritative", "provisional", "rejected", "unmapped"]
SourceKind = Literal["practice_exam"]
MasteryAction = Literal["practice_quiz", "flashcards", "review_notes", "past_papers"]


class DifficultyCounts(BaseModel):
    attempts: int
    correct: int


class MasteryEvidence(BaseModel):
    """The facts the category was derived from, so a student can check the claim."""

    attempts: int = 0
    correct: int = 0
    incorrect: int = 0
    distinct_questions: int = 0
    weighted_credit: float = 0.0
    weighted_total: float = 0.0
    by_difficulty: dict[str, DifficultyCounts] = {}
    explanation: list[str] = []
    includes_superseded_work: bool = False
    thresholds: dict[str, float] = {}


class TopicMasteryDetail(BaseModel):
    topic_id: UUID
    title: str
    number: str | None = None
    unit_id: UUID | None = None
    unit_title: str | None = None

    # What the student demonstrated.
    category: MasteryCategory
    estimated_mastery: float | None
    confidence: float
    attempts: int
    correct: int
    incorrect: int
    distinct_questions: int

    # History, retention and scheduling, kept apart from each other.
    demonstrated_mastery: float | None
    demonstrated_at: datetime | None
    estimated_retention: float | None
    # The decay alone, which is what decides whether a topic has faded. Kept apart from
    # the absolute estimate so weakness is never read as forgetting.
    retained_fraction: float | None = None
    next_review_at: datetime | None
    due_for_review: bool
    overdue_days: float | None
    interval_days: int
    first_attempt_at: datetime | None
    last_attempt_at: datetime | None

    # What the lectures did, reported beside mastery and never folded into it.
    coverage_status: CoverageStatus
    taught: bool

    includes_superseded_work: bool
    evidence: MasteryEvidence


class MasteryCategoryCounts(BaseModel):
    not_assessed: int = 0
    insufficient_evidence: int = 0
    learning: int = 0
    developing: int = 0
    proficient: int = 0
    strong: int = 0


class MasterySummary(BaseModel):
    """Aggregated mastery. `assessed_topics` is the sample this summary rests on."""

    total_topics: int
    assessed_topics: int
    categories: MasteryCategoryCounts
    average_estimated_mastery: float | None
    average_confidence: float | None
    attempts: int
    correct: int
    distinct_questions: int
    due_for_review: int


class TeachingSummary(BaseModel):
    total_topics: int
    covered: int
    partially_covered: int
    mentioned: int
    not_covered: int
    coverage_percentage: float


class UnitMastery(BaseModel):
    unit_id: UUID | None
    title: str
    teaching: TeachingSummary
    mastery: MasterySummary
    topics: list[TopicMasteryDetail]


class EvidenceCoverage(BaseModel):
    """How much of the student's answered practice could be attributed to a topic."""

    answered_questions: int
    mapped_questions: int
    unmapped_questions: int


class MasteryOverview(BaseModel):
    course_id: UUID
    syllabus_document_id: UUID | None
    computed_at: datetime
    teaching: TeachingSummary
    mastery: MasterySummary
    evidence_coverage: EvidenceCoverage
    unattributed_attempts: int
    thresholds: dict[str, float]
    units: list[UnitMastery]


class AttemptRecord(BaseModel):
    """One graded answer. Read from the exam that holds it; never modified here."""

    source_kind: SourceKind
    source_id: UUID
    question_index: int
    prompt: str
    difficulty: str
    correct: bool
    answered_at: datetime
    provenance: MappingProvenance


class TopicMasteryResponse(TopicMasteryDetail):
    course_id: UUID
    syllabus_document_id: UUID | None
    description: str | None = None
    attempt_history: list[AttemptRecord]
    recommendations: list["MasteryRecommendation"]


class MasteryRecommendation(BaseModel):
    topic_id: UUID
    title: str
    unit_id: UUID | None = None
    unit_title: str | None = None
    category: MasteryCategory
    estimated_mastery: float | None
    confidence: float
    estimated_retention: float | None
    due_for_review: bool
    priority: float
    reasons: list[str]
    actions: list["RecommendedAction"]


class RecommendedAction(BaseModel):
    """An action the student can actually take, with what it points at."""

    action: MasteryAction
    label: str
    reason: str
    topic_id: UUID
    available: bool
    count: int | None = None


class RevisionQueueResponse(BaseModel):
    course_id: UUID
    syllabus_document_id: UUID | None
    generated_at: datetime
    due_now: list[MasteryRecommendation]
    weak: list[MasteryRecommendation]
    not_assessed: list[MasteryRecommendation]


class QuestionMappingItem(BaseModel):
    source_kind: SourceKind
    source_id: UUID
    question_index: int
    prompt: str
    difficulty: str
    topic_id: UUID | None
    topic_title: str | None
    provenance: MappingProvenance | None
    status: QuestionState
    confidence: float | None
    counts_towards_mastery: bool


class QuestionMappingReport(BaseModel):
    course_id: UUID
    total_questions: int
    authoritative: int
    provisional: int
    rejected: int
    unmapped: int
    items: list[QuestionMappingItem]


class MappingDecision(BaseModel):
    topic_id: UUID | None = None
    reject: bool = False


class MappingResult(BaseModel):
    source_kind: SourceKind
    source_id: UUID
    question_index: int
    topic_id: UUID
    provenance: MappingProvenance
    status: MappingStatus
    confidence: float
    counts_towards_mastery: bool


class TopicCohortInsight(BaseModel):
    """One topic across a class. Counts only; no student is named or identifiable."""

    topic_id: UUID
    title: str
    unit_id: UUID | None
    unit_title: str | None
    coverage_status: CoverageStatus
    taught: bool
    students_enrolled: int
    students_assessed: int
    sample_size: int
    average_estimated_mastery: float | None
    average_confidence: float | None
    categories: MasteryCategoryCounts
    attempts: int
    reportable: bool
    note: str | None = None


class CohortInsights(BaseModel):
    course_id: UUID
    syllabus_document_id: UUID | None
    generated_at: datetime
    students_enrolled: int
    minimum_sample_size: int
    teaching: TeachingSummary
    topics: list[TopicCohortInsight]


TopicMasteryResponse.model_rebuild()
MasteryRecommendation.model_rebuild()
