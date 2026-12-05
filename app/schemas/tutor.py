from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints

from app.schemas.conversation import ConversationMessageResponse, ConversationThreadResponse

TutorLevel = Literal["beginner", "detailed", "exam_oriented", "example_based"]


class TutorLecture(BaseModel):
    number: int
    lecture_id: UUID
    note_id: UUID
    title: str
    class_title: str | None = None
    class_date: date | None = None


class TutorContext(BaseModel):
    course_id: UUID
    course_title: str
    course_code: str | None = None
    lectures: list[TutorLecture]


class TutorConversationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    course_id: UUID
    lecture_id: UUID | None = None


class TutorSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=1500)]
    section: Annotated[str, StringConstraints(max_length=200)] | None = None
    note_id: UUID | None = None


class TutorQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=2000)]
    level: TutorLevel | None = None
    input_mode: Literal["text", "voice"] = "text"
    selection: TutorSelection | None = None
    # Voice chat: short spoken answers that end with a question for the student.
    conversation: bool = False


class TutorConversation(ConversationThreadResponse):
    messages: list[ConversationMessageResponse]


class TranscriptionResponse(BaseModel):
    text: str


class TutorSpeechRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    voice: Annotated[str, StringConstraints(max_length=40)] = "Sulafat"
    accent: Literal["indian", "american", "british"] = "indian"


class TutorVoice(BaseModel):
    id: str
    label: str
    description: str
    tone: str


class TutorAccent(BaseModel):
    id: str
    label: str


class TutorVoices(BaseModel):
    available: bool
    default_voice: str
    default_accent: str
    voices: list[TutorVoice]
    accents: list[TutorAccent]
