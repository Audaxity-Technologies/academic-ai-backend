"""The academic situation a course or a student sits in, for any education segment.

Minutes serves school students, coaching students and college students from one engine.
Those three worlds name the same handful of ideas differently — a grade is a batch is a
year, a term is a cycle is a semester — so this is one table with every academic field
optional, rather than three parallel models.

| Concept             | School        | Coaching           | College            |
| ------------------- | ------------- | ------------------ | ------------------ |
| `academic_level`    | Grade 10      | JEE Advanced 2027  | Year 2             |
| `learning_group`    | Section B     | Weekend batch      | Section A          |
| `academic_period`   | Term 2        | Cycle 3            | Semester 4         |
| `target_examination`| CBSE Board    | JEE Advanced       | —                  |
| `subject_area`      | Mathematics   | Physics            | Database Systems   |

Nothing here hardcodes a grade range, a semester number, a board or an examination name:
`academic_level` and the rest are free text with their own labels, and `details` carries
anything a segment needs that these columns do not. A course without a context is as
valid as one with it, which is what keeps every existing row and response unchanged.

This is the student-side shape only. Institutional onboarding, campus and department
administration, bulk faculty management and billing are out of scope; an `institution_id`
can be added beside `institution_name` later without touching any student row.
"""
import uuid
from datetime import date, datetime

from sqlalchemy import (
    CheckConstraint, Date, DateTime, ForeignKey, Index, String, func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base

SCHOOL = "school"
COACHING = "coaching"
COLLEGE = "college"
INDEPENDENT = "independent"
SEGMENTS = (SCHOOL, COACHING, COLLEGE, INDEPENDENT)

# What each segment usually calls the optional fields, so a screen can label them
# correctly without the segment being baked into the frontend.
SEGMENT_LABELS = {
    SCHOOL: {"academic_level": "Grade", "learning_group": "Class section",
             "academic_period": "Term", "subject_area": "Subject",
             "target_examination": "Board examination"},
    COACHING: {"academic_level": "Programme", "learning_group": "Batch",
               "academic_period": "Cycle", "subject_area": "Subject",
               "target_examination": "Target examination"},
    COLLEGE: {"academic_level": "Year", "learning_group": "Section",
              "academic_period": "Semester", "subject_area": "Course",
              "target_examination": "University examination"},
    INDEPENDENT: {"academic_level": "Level", "learning_group": "Group",
                  "academic_period": "Period", "subject_area": "Subject",
                  "target_examination": "Examination"},
}


class AcademicContext(Base):
    __tablename__ = "academic_contexts"

    __table_args__ = (
        CheckConstraint(
            "segment IN ('school', 'coaching', 'college', 'independent')",
            name="ck_academic_contexts_segment",
        ),
        CheckConstraint(
            "starts_on IS NULL OR ends_on IS NULL OR starts_on <= ends_on",
            name="ck_academic_contexts_dates",
        ),
        Index("ix_academic_contexts_segment_level", "segment", "academic_level"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True,
                                          default=uuid.uuid4)

    # Who created it. A teacher setting up their courses, or a student describing their
    # own situation; both are legitimate and neither implies an institution record.
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), index=True,
    )

    segment: Mapped[str] = mapped_column(String(20), nullable=False,
                                         default=INDEPENDENT)

    # A name only. Not a foreign key, because institution administration is out of scope
    # and a student should be able to say where they study without one existing.
    institution_name: Mapped[str | None] = mapped_column(String(255))

    academic_level: Mapped[str | None] = mapped_column(String(120))
    learning_group: Mapped[str | None] = mapped_column(String(120))
    academic_period: Mapped[str | None] = mapped_column(String(120))
    target_examination: Mapped[str | None] = mapped_column(String(160))
    subject_area: Mapped[str | None] = mapped_column(String(160))
    academic_year: Mapped[str | None] = mapped_column(String(40))

    starts_on: Mapped[date | None] = mapped_column(Date)
    ends_on: Mapped[date | None] = mapped_column(Date)

    # Anything a segment needs that the columns above do not carry.
    details: Mapped[dict | None] = mapped_column(JSONB)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(),
        nullable=False,
    )

    courses = relationship("Course", back_populates="academic_context")

    def labels(self) -> dict[str, str]:
        return SEGMENT_LABELS.get(self.segment, SEGMENT_LABELS[INDEPENDENT])

    def describe(self) -> str:
        """A short human line, built only from the fields that are actually filled in."""
        parts = [self.academic_level, self.learning_group, self.academic_period]
        return " · ".join(part for part in parts if part)
