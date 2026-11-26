"""Request and response shapes for the teaching planner API.

Requests are validated tightly because they are what a teacher's edits come in as.
Composite reports (the dashboard, the progress read, the planned-versus-taught
comparison) are returned as plain dictionaries built by their services: they are
assembled from several sources and a response model over them would duplicate every
field without adding a guarantee, since the service is the only producer.
"""
from datetime import date, datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
Objective = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]

ClassKind = Literal["lecture", "revision", "assessment", "buffer"]
ClassStatus = Literal["planned", "completed", "cancelled"]


class ProposePlanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Dates with no class, skipped when the plan is scheduled. Capped at a sensible
    # number of days: a term with more than 120 holidays is a data-entry error.
    holidays: list[date] = Field(default_factory=list, max_length=120)
    # Lets a teacher regenerate without a model call, which produces the deterministic
    # syllabus-order plan. Useful when a provider is down or the teacher only wants a
    # mechanical starting point to edit.
    use_model: bool = True


class ReschedulePlanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start_date: date | None = None
    holidays: list[date] = Field(default_factory=list, max_length=120)


class AddClassRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Title
    kind: ClassKind = "lecture"
    # Insert directly after this sequence number. Omitted means append to the end.
    after_sequence: int | None = Field(default=None, ge=0, le=400)
    duration_minutes: int | None = Field(default=None, ge=10, le=600)
    scheduled_on: date | None = None
    objectives: list[Objective] = Field(default_factory=list, max_length=8)


class UpdateClassRequest(BaseModel):
    """Every field optional. Only what the teacher sent is changed.

    `scheduled_on` and `teaching_notes` use explicit-set semantics, so sending them as
    null clears them rather than being ignored: a teacher must be able to un-date a
    class they have postponed indefinitely.
    """

    model_config = ConfigDict(extra="forbid")

    title: Title | None = None
    kind: ClassKind | None = None
    status: ClassStatus | None = None
    duration_minutes: int | None = Field(default=None, ge=10, le=600)
    scheduled_on: date | None = None
    objectives: list[Objective] | None = Field(default=None, max_length=8)
    teaching_notes: str | None = Field(default=None, max_length=4000)


class SetClassTopicsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    topic_ids: list[UUID] = Field(max_length=60)


class MoveTopicRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    topic_id: UUID
    from_class_id: UUID
    to_class_id: UUID

    @model_validator(mode="after")
    def check_distinct(self) -> Self:
        if self.from_class_id == self.to_class_id:
            raise ValueError("Choose a different class to move the topic into.")
        return self


class LinkLectureRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Null detaches the lecture from any planned class, which is how a teacher
    # corrects a lecture linked to the wrong session.
    planned_class_id: UUID | None = None


class PlannedTopicResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    syllabus_topic_id: UUID
    title: str
    number: str | None = None
    unit_id: UUID | None = None
    position: int
    allocated_minutes: int | None = None
    source: str


class PlannedClassResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    sequence: int
    title: str
    kind: str
    status: str
    scheduled_on: date | None
    duration_minutes: int
    objectives: list[str] = Field(default_factory=list)
    teaching_notes: str | None = None
    completed_at: datetime | None = None
    topics: list[PlannedTopicResponse] = Field(default_factory=list)


class TeachingPlanResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    course_id: UUID
    syllabus_document_id: UUID | None
    version: int
    status: str
    source: str
    assumptions: list[str] = Field(default_factory=list)
    basis: dict = Field(default_factory=dict)
    approved_at: datetime | None
    created_at: datetime
    updated_at: datetime
    classes: list[PlannedClassResponse] = Field(default_factory=list)
    # Totals the client would otherwise recompute on every render.
    total_classes: int = 0
    lecture_classes: int = 0
    scheduled_through: date | None = None
