from datetime import date, datetime
from typing import Annotated, Self
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    StringConstraints,
    model_validator,
)

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
Code = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Department = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)]

# The timetable the teaching planner schedules against. Bounded to what a real
# timetable can hold: a course that met more than three times a day every day would
# break the date arithmetic rather than represent anything.
ClassesPerWeek = Annotated[int, Field(ge=1, le=21)]
ClassDuration = Annotated[int, Field(ge=10, le=600)]


class CourseDelivery(BaseModel):
    """How a course is delivered. Every field optional, by design.

    A course created before the teaching planner existed has none of these, and a
    teacher who just wants to record a lecture should not be made to fill in a
    timetable first. The planner asks for what it needs when it needs it.
    """

    semester: Label | None = None
    department: Department | None = None
    start_date: date | None = None
    end_date: date | None = None
    classes_per_week: ClassesPerWeek | None = None
    class_duration_minutes: ClassDuration | None = None

    @model_validator(mode="after")
    def check_term_dates(self) -> Self:
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValueError("The course end date cannot be before its start date.")
        return self


class CourseCreate(CourseDelivery):
    name: Name
    code: Code
    description: str | None = Field(default=None, max_length=4000)


class CourseUpdate(CourseDelivery):
    name: Name | None = None
    code: Code | None = None
    description: str | None = Field(default=None, max_length=4000)
    is_active: bool | None = None


class CourseStudentEnrollment(BaseModel):
    email: EmailStr


class CourseResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    code: str
    description: str | None
    teacher_id: UUID
    is_active: bool
    created_at: datetime
    updated_at: datetime

    semester: str | None = None
    department: str | None = None
    start_date: date | None = None
    end_date: date | None = None
    classes_per_week: int | None = None
    class_duration_minutes: int | None = None
