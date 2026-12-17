"""Response shapes for the student application shell: home, account, library.

Two conventions hold throughout. Teaching coverage and personal mastery never share a
field. And anything that has not been measured is `None`, never `0`, so a screen can say
"not assessed yet" instead of drawing an empty progress bar that reads as failure.
"""
from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.core.constants import NoteStatus, UserRole

Segment = Literal["school", "coaching", "college", "independent"]
ExplanationStyle = Literal["beginner", "detailed", "exam_oriented", "example_based"]
BookmarkKind = Literal["note", "lecture", "topic", "question_paper"]
NotificationKind = Literal[
    "note_approved", "lecture_added", "revision_due", "study_plan_reminder",
    "assessment_result", "exam_approaching",
]
MasteryCategory = Literal[
    "not_assessed", "insufficient_evidence", "learning", "developing", "proficient",
    "strong",
]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=255)]
Label = Annotated[str, StringConstraints(strip_whitespace=True, max_length=160)]


# --- Academic context -----------------------------------------------------------------

class AcademicContextInput(BaseModel):
    """Every academic field is optional, so one shape serves all three segments."""

    segment: Segment = "independent"
    institution_name: ShortText | None = None
    academic_level: Label | None = None
    learning_group: Label | None = None
    academic_period: Label | None = None
    target_examination: Label | None = None
    subject_area: Label | None = None
    academic_year: Annotated[str, StringConstraints(max_length=40)] | None = None
    starts_on: date | None = None
    ends_on: date | None = None
    details: dict = Field(default_factory=dict)


class AcademicContextResponse(BaseModel):
    id: UUID
    segment: Segment
    institution_name: str | None
    academic_level: str | None
    learning_group: str | None
    academic_period: str | None
    target_examination: str | None
    subject_area: str | None
    academic_year: str | None
    starts_on: date | None
    ends_on: date | None
    details: dict
    # What this segment calls each field, so the interface never hardcodes "Semester".
    labels: dict[str, str]
    summary: str


class CourseContextUpdate(BaseModel):
    academic_context_id: UUID | None = None


# --- Profile and preferences ----------------------------------------------------------

class StudentPreferences(BaseModel):
    explanation_style: ExplanationStyle | None = None
    preferred_language: Annotated[str, StringConstraints(max_length=20)] | None = None
    daily_study_minutes: int | None = Field(default=None, ge=0, le=1440)
    study_reminders: bool = True
    revision_reminders: bool = True
    result_notifications: bool = True
    material_notifications: bool = True
    reduce_motion: bool = False
    larger_text: bool = False
    high_contrast: bool = False


class PreferencesUpdate(BaseModel):
    """Only the fields that are sent are changed."""

    model_config = ConfigDict(extra="forbid")

    explanation_style: ExplanationStyle | None = None
    preferred_language: Annotated[str, StringConstraints(max_length=20)] | None = None
    daily_study_minutes: int | None = Field(default=None, ge=0, le=1440)
    study_reminders: bool | None = None
    revision_reminders: bool | None = None
    result_notifications: bool | None = None
    material_notifications: bool | None = None
    reduce_motion: bool | None = None
    larger_text: bool | None = None
    high_contrast: bool | None = None


class ProfileCourse(BaseModel):
    id: UUID
    name: str
    code: str
    academic_context: AcademicContextResponse | None


class StudentProfileResponse(BaseModel):
    user_id: UUID
    full_name: str
    email: str
    role: UserRole
    created_at: datetime
    academic_context: AcademicContextResponse | None
    courses: list[ProfileCourse]
    preferences: StudentPreferences
    updated_at: datetime


# --- Bookmarks ------------------------------------------------------------------------

class BookmarkCreate(BaseModel):
    kind: BookmarkKind
    target_id: UUID
    note: Annotated[str, StringConstraints(max_length=1000)] | None = None


class BookmarkResponse(BaseModel):
    id: UUID
    kind: BookmarkKind
    target_id: UUID
    course_id: UUID | None
    title: str
    subtitle: str | None
    note: str | None
    link: str
    created_at: datetime


class BookmarkList(BaseModel):
    items: list[BookmarkResponse]
    total: int
    # Bookmarks whose material is gone or no longer published, counted but not listed.
    unavailable: int


# --- Notes library --------------------------------------------------------------------

class LibraryNote(BaseModel):
    note_id: UUID
    title: str
    status: NoteStatus
    created_at: datetime
    updated_at: datetime
    lecture_id: UUID
    lecture_title: str
    course_id: UUID
    course_name: str
    course_code: str
    # The note's own summary, when it wrote one. Never generated here.
    summary: str | None
    has_pdf: bool
    bookmarked: bool


class LibraryFilters(BaseModel):
    course_id: UUID | None
    lecture_id: UUID | None
    topic_id: UUID | None
    search: str | None
    bookmarked: bool


class NoteLibraryResponse(BaseModel):
    items: list[LibraryNote]
    total: int
    limit: int
    offset: int
    filters: LibraryFilters


class LibraryCourseFacet(BaseModel):
    course_id: UUID
    name: str
    code: str
    notes: int


class LibraryFacets(BaseModel):
    courses: list[LibraryCourseFacet]
    total_notes: int


class CourseLecture(BaseModel):
    lecture_id: UUID
    title: str
    created_at: datetime
    status: str
    source_type: str
    language: str | None
    alignment_status: str | None
    has_transcript: bool
    note_id: UUID | None
    note_status: NoteStatus | None
    notes_available: bool


# --- Notifications --------------------------------------------------------------------

class NotificationResponse(BaseModel):
    id: UUID
    kind: NotificationKind
    course_id: UUID | None
    title: str
    body: str | None
    link: str | None
    details: dict | None
    read_at: datetime | None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class NotificationList(BaseModel):
    items: list[NotificationResponse]
    total: int
    unread: int


# --- Dashboard ------------------------------------------------------------------------

class DashboardStudent(BaseModel):
    user_id: UUID
    full_name: str
    role: UserRole
    academic_context: AcademicContextResponse | None


class DashboardCourse(BaseModel):
    course_id: UUID
    name: str
    code: str
    academic_context: AcademicContextResponse | None


class RecentNote(BaseModel):
    note_id: UUID
    title: str
    lecture_id: UUID
    lecture_title: str
    course_id: UUID
    course_name: str
    updated_at: datetime
    link: str


class RecentPractice(BaseModel):
    exam_id: UUID
    course_id: UUID
    difficulty: str
    questions: int
    created_at: datetime
    submitted: bool
    score: int | None
    link: str


class ContinueLearning(BaseModel):
    notes: list[RecentNote]
    practice: RecentPractice | None
    # Three separate facts, deliberately not collapsed into one. `has_history` is
    # true only when this student has their own practice set; `has_material` when a
    # teacher has published notes at all. Reporting notes as history told a student
    # who had opened nothing that they had four things in progress.
    has_history: bool
    has_material: bool = False
    # Always false while nothing records which notes a student has opened. It is
    # here so the interface cannot drift back into claiming otherwise unnoticed.
    notes_are_personal: bool = False


class TodaySession(BaseModel):
    session_id: UUID
    goal_id: UUID
    goal_title: str
    course_id: UUID
    course_name: str
    title: str
    minutes: int
    status: str
    topic_id: UUID | None
    # "plan" is the student's own commitment. Recommendations are reported separately so
    # the two are never confused.
    source: Literal["plan"]


class TodayPlan(BaseModel):
    sessions: list[TodaySession]
    planned_minutes: int
    completed_minutes: int
    due_flashcards: int
    due_reviews: int
    has_plan: bool


class CourseMasteryBrief(BaseModel):
    assessed_topics: int
    categories: dict[str, int]
    average_estimated_mastery: float | None
    average_confidence: float | None
    due_for_review: int


class CourseProgressBrief(BaseModel):
    course_id: UUID
    name: str
    code: str
    syllabus_topics: int
    mastery: CourseMasteryBrief


class ProgressTotals(BaseModel):
    courses: int
    assessed_topics: int
    syllabus_topics: int
    average_estimated_mastery: float | None
    attempts: int


class ProgressSummary(BaseModel):
    courses: list[CourseProgressBrief]
    totals: ProgressTotals
    # False means nothing has been measured, which a screen must show as absent.
    has_evidence: bool


class WeakTopicAction(BaseModel):
    label: str
    link: str


class WeakTopic(BaseModel):
    topic_id: UUID
    title: str
    course_id: UUID
    course_name: str | None
    category: MasteryCategory
    estimated_mastery: float
    confidence: float
    incorrect: int
    attempts: int
    estimated_retention: float | None
    due_for_review: bool
    reasons: list[str]
    action: WeakTopicAction


class DashboardAnnouncement(BaseModel):
    id: UUID
    kind: str
    text: str
    source: str
    happens_on: date | None
    days_remaining: int | None
    course_id: UUID
    course_name: str
    link: str


class UpcomingItem(BaseModel):
    # Null for a test or deadline the teacher announced: it is not the student's goal.
    goal_id: UUID | None
    title: str
    kind: str
    deadline: date
    days_remaining: int
    course_id: UUID
    course_name: str
    link: str


class DashboardRecommendation(BaseModel):
    kind: str
    title: str
    # Always the observed facts behind the suggestion.
    reason: str
    link: str
    priority: float


class NotificationBrief(BaseModel):
    id: UUID
    kind: NotificationKind
    title: str
    body: str | None
    link: str | None
    created_at: datetime
    read: bool


class NotificationSummary(BaseModel):
    unread: int
    latest: list[NotificationBrief]


class StudentDashboard(BaseModel):
    generated_at: datetime
    student: DashboardStudent
    courses: list[DashboardCourse]
    continue_learning: ContinueLearning
    today: TodayPlan
    progress: ProgressSummary
    weak_topics: list[WeakTopic]
    announcements: list[DashboardAnnouncement] = Field(default_factory=list)
    upcoming: list[UpcomingItem]
    recommendations: list[DashboardRecommendation]
    notifications: NotificationSummary
