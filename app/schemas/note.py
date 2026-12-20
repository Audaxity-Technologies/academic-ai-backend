from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, field_validator

from app.core.constants import NoteStatus


class Example(BaseModel):
    description: str
    illustration: str


class Definition(BaseModel):
    term: str
    definition: str


class Diagram(BaseModel):
    type: str
    mermaid_code: str | None = None


class NotePicture(BaseModel):
    """A picture a teacher chose for a section, with the credit its licence requires."""

    file: str
    title: str
    url: str
    source: str
    author: str = "Unknown author"
    licence: str
    licence_url: str | None = None
    article: str | None = None
    width: int = 0
    height: int = 0

    @field_validator("url", "source")
    @classmethod
    def only_wikimedia(cls, value: str) -> str:
        # Notes can be edited as JSON by their teacher, and students' browsers load
        # these addresses, so nothing but the one library they come from is accepted.
        if not value.startswith((
                "https://upload.wikimedia.org/", "https://thumb.wikimedia.org/",
                "https://commons.wikimedia.org/")):
            raise ValueError("Pictures must come from Wikimedia Commons")
        return value


class Explorer(BaseModel):
    """A figure whose numbers the student moves. Validated by
    `app.ai.notes.interactive`, which is where its rules live."""

    title: str
    caption: str | None = None
    variables: list[dict]
    outputs: list[dict]
    plot: dict | None = None


class NoteSection(BaseModel):
    heading: str
    explanation: str
    examples: list[Example] = []
    definitions: list[Definition] = []
    formulas: list[str] = []
    # Optional, because most sections do not have a diagram and never did. While this
    # was required, a single section without one failed response validation and
    # returned 500 for `GET /notes/course/{id}` — so one ordinary note took out the
    # student's entire lecture library, not just itself. The reader has always
    # rendered a missing diagram by leaving it out.
    diagram: Diagram | None = None
    # Rare, and dropped rather than repaired when the model gets it wrong.
    interactive: Explorer | None = None
    instructor_emphasis: list[str] = []
    common_misconceptions: list[str] = []
    pictures: list[NotePicture] = []


class QuestionAnswer(BaseModel):
    question: str
    answer: str


class NoteContent(BaseModel):
    title: str
    summary: str
    # All defaulted for the same reason as `diagram`: these describe what a note
    # happens to contain, not what it must contain, and a note that omits one is
    # readable. Requiring them meant a list endpoint could be brought down by the
    # least complete note in it.
    learning_objectives: list[str] = []
    sections: list[NoteSection] = []
    questions_and_answers: list[QuestionAnswer] = []
    revision_summary: str | None = None


class NoteCreate(BaseModel):
    lecture_id: UUID
    title: str
    content: NoteContent


class NoteUpdate(BaseModel):
    title: str | None = None
    content: NoteContent | None = None
    status: NoteStatus | None = None


class NoteResponse(BaseModel):
    id: UUID
    lecture_id: UUID
    title: str
    content: NoteContent
    pdf_path: str | None
    html_path: str | None
    status: NoteStatus
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class CourseNoteResponse(NoteResponse):
    """A note as listed for its course, with the lecture it came from.

    Students find notes by lecture ("Lecture 3"), so the list carries what the
    student page needs to number and date them: when the lecture was recorded,
    and the planned class it was delivered for, when the teacher recorded it from
    one. All optional: a lecture recorded outside the plan has no class.
    """

    lecture_title: str | None = None
    lecture_recorded_at: datetime | None = None
    class_sequence: int | None = None
    class_title: str | None = None
    class_date: date | None = None

