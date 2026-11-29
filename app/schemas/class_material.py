"""Shapes for generated teaching material.

Every model forbids extra keys and bounds every list. Two reasons, both learned from
the note pipeline already in this codebase: a model that invents an extra field is
telling you it misunderstood the task, and an unbounded list is how one bad response
turns into a sixty-slide deck or a two-hundred-question assignment.

The bounds are pedagogical as much as defensive. Six bullets is roughly the most a
class can read off a projected slide while still listening, so the schema refuses a
seventh rather than letting the model write a wall of text and calling it a
presentation.
"""
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Line = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]
Heading = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
Body = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]

MaterialKind = Literal[
    "teaching_pdf", "notes", "ppt", "examples", "practice", "activities", "recap",
    "assignment",
]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---- the teaching document (the detailed PDF a teacher teaches from) ---------
#
# This is the largest generated artefact in the product, and it is deliberately NOT
# produced by one model call. A class with several topics would exceed a single
# response, and the failure mode of asking anyway is silent truncation — a lesson
# that stops mid-sentence, which is worse than a refusal because a teacher only finds
# out in front of a class. `app/ai/materials/teaching_document.py` generates one
# explanation per allocated topic and then the surrounding framework, and validates
# that every allocated topic came back before anything is rendered.


class Term(Strict):
    term: Heading
    definition: Body


class TopicExample(Strict):
    description: Heading
    walkthrough: Body
    # Present for technical subjects; omitted rather than invented for others.
    code: str | None = Field(default=None, max_length=4000)
    output: str | None = Field(default=None, max_length=2000)


class TopicExplanation(Strict):
    """Section C, for one allocated syllabus topic. The bulk of the document."""

    # Must correspond to a topic the plan allocated to this class. The builder checks
    # this rather than trusting it, so a model that renames or invents a topic is
    # rejected instead of producing a lesson about something else.
    topic: Heading
    fundamentals: Body
    terminology: list[Term] = Field(default_factory=list, max_length=12)
    how_it_works: Body
    steps: list[Line] = Field(default_factory=list, max_length=14)
    # A table or diagram described in words, so the renderer stays text-only and no
    # image generation is involved.
    illustration: str | None = Field(default=None, max_length=3000)
    examples: list[TopicExample] = Field(default_factory=list, max_length=5)
    misconceptions: list[Line] = Field(default_factory=list, max_length=8)
    real_world: list[Line] = Field(default_factory=list, max_length=6)


class TimingBlock(Strict):
    """Section D: one slice of the suggested teaching flow."""

    minutes: int = Field(ge=1, le=240)
    activity: Heading
    detail: str | None = Field(default=None, max_length=1200)


class Doubt(Strict):
    doubt: Body
    response: Body


class ClassActivity(Strict):
    title: Heading
    minutes: int = Field(ge=1, le=120)
    instructions: Body


class Interaction(Strict):
    """Section F: what the teacher asks and what the class does."""

    questions_to_ask: list[Line] = Field(default_factory=list, max_length=10)
    discussion_prompts: list[Line] = Field(default_factory=list, max_length=6)
    activities: list[ClassActivity] = Field(default_factory=list, max_length=4)
    likely_doubts: list[Doubt] = Field(default_factory=list, max_length=8)


class QA(Strict):
    question: Body
    answer: Body


class MCQ(Strict):
    question: Body
    options: list[Line] = Field(min_length=2, max_length=6)
    answer: Line


class Homework(Strict):
    task: Body
    guidance: str | None = Field(default=None, max_length=1500)


class Assessment(Strict):
    """Section G: end-of-class checks, with an answer key."""

    conceptual: list[QA] = Field(default_factory=list, max_length=10)
    application: list[QA] = Field(default_factory=list, max_length=8)
    mcqs: list[MCQ] = Field(default_factory=list, max_length=10)
    homework: Homework | None = None


class Prerequisites(Strict):
    """Section B: what students should already know, and the recap."""

    prior_knowledge: list[Line] = Field(default_factory=list, max_length=10)
    recap_points: list[Line] = Field(default_factory=list, max_length=8)
    recap_narrative: str | None = Field(default=None, max_length=3000)


class ClassSummary(Strict):
    """Section H."""

    key_takeaways: list[Line] = Field(default_factory=list, max_length=10)
    definitions: list[Term] = Field(default_factory=list, max_length=12)
    formulas: list[Line] = Field(default_factory=list, max_length=10)
    topics_completed: list[Line] = Field(default_factory=list, max_length=20)
    next_class_preview: str | None = Field(default=None, max_length=2000)


class TeachingFramework(Strict):
    """Everything around the topic explanations: one model call, not per topic."""

    prerequisites: Prerequisites
    timing: list[TimingBlock] = Field(min_length=1, max_length=14)
    interaction: Interaction
    assessment: Assessment
    summary: ClassSummary


class TeachingDocument(Strict):
    """The complete teaching document. Assembled, validated, then rendered to PDF."""

    title: Heading
    # Section A is built by the server from the course, plan and class rows. It is
    # never asked of the model, because the model has no business restating facts the
    # database already holds.
    class_info: dict
    prerequisites: Prerequisites
    topics: list[TopicExplanation] = Field(min_length=1, max_length=20)
    timing: list[TimingBlock] = Field(default_factory=list, max_length=14)
    interaction: Interaction
    assessment: Assessment
    summary: ClassSummary
    # Set by the server, not the model, when the allocated topics need more minutes
    # than the timetable gives this class. Surfaced rather than silently absorbed.
    capacity_warning: str | None = Field(default=None, max_length=600)
    # How the document was produced, for the teacher and for debugging.
    generation: dict = Field(default_factory=dict)


# ---- notes -------------------------------------------------------------------

class NotesSection(Strict):
    heading: Heading
    explanation: Body
    key_points: list[Line] = Field(default_factory=list, max_length=10)
    board_work: str | None = Field(default=None, max_length=2000)


class TeachingNotes(Strict):
    title: Heading
    overview: Body
    sections: list[NotesSection] = Field(min_length=1, max_length=12)
    common_misconceptions: list[Line] = Field(default_factory=list, max_length=10)
    closing_summary: Body


# ---- presentation ------------------------------------------------------------

# A projected bullet, not a sentence. Capped at 80 characters — roughly eight words —
# because the constraint is the back row of a seventy-seat hall, not the page. The
# previous cap was 400, and the decks showed it: paragraphs set in 17pt.
SlideBullet = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)
]
# A heading is the takeaway, so it has to fit on one line at 34pt.
SlideHeading = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=70)
]


class Slide(Strict):
    """One projected slide.

    The layout vocabulary is deliberately specific rather than a generic "content"
    bucket. Naming what a slide is for is what makes every class's deck come out the
    same shape, which is the point: a student should recognise the structure before
    they read a word of it, and a teacher should know where they are in the hour.
    The older generic layouts are kept so decks generated before this change still
    load.
    """

    layout: Literal[
        "title",      # class number, title, course
        "agenda",     # what today covers, with minute markers
        "recap",      # where we left off last class
        "objectives", # what a student can do afterwards
        "concept",    # one idea, defined
        "mechanism",  # how and why it works
        "diagram",    # a visual the teacher draws or shows
        "example",    # worked, with the steps
        "compare",    # two things side by side
        "question",   # put to the class, answered aloud
        "mistakes",   # what goes wrong, and the correction
        "summary",    # the takeaways
        "practice",   # what students do after the class
        "next",       # what the next class covers
        # Kept for decks generated before the vocabulary was widened.
        "content",
    ]
    heading: SlideHeading
    # Five, not six. One fewer bullet is one more that gets read.
    bullets: list[SlideBullet] = Field(default_factory=list, max_length=5)
    # What the teacher says, not what is projected. The detail belongs here, where the
    # teacher can see it and the class cannot.
    speaker_notes: str | None = Field(default=None, max_length=2000)
    # Minutes this slide should take. Present so the deck itself carries the pacing a
    # teacher actually needs, rather than leaving it in a separate document.
    minutes: int | None = Field(default=None, ge=1, le=60)
    # What to draw on the board or show, described concretely in words. Rendered as an
    # instruction box on the slide. No image generation is involved: a wrong generated
    # diagram on a projector is worse than a clear instruction to draw the right one.
    visual: str | None = Field(default=None, max_length=600)


class DeckSpec(Strict):
    title: Heading
    subtitle: str | None = Field(default=None, max_length=300)
    slides: list[Slide] = Field(min_length=3, max_length=45)


# ---- worked examples ---------------------------------------------------------

class WorkedExample(Strict):
    title: Heading
    problem: Body
    solution_steps: list[Line] = Field(min_length=1, max_length=12)
    takeaway: Line


class ExampleSet(Strict):
    examples: list[WorkedExample] = Field(min_length=1, max_length=8)


# ---- practice questions ------------------------------------------------------

class PracticeQuestion(Strict):
    question: Body
    kind: Literal["mcq", "short", "long", "numerical"]
    options: list[Line] = Field(default_factory=list, max_length=6)
    answer: Body
    marks: int = Field(ge=1, le=25)
    difficulty: Literal["easy", "medium", "hard"]
    topic: str | None = Field(default=None, max_length=200)


class PracticeSet(Strict):
    questions: list[PracticeQuestion] = Field(min_length=1, max_length=25)


# ---- classroom activities ----------------------------------------------------

class Activity(Strict):
    title: Heading
    format: Literal["pair", "group", "individual", "demonstration", "discussion"]
    duration_minutes: int = Field(ge=2, le=120)
    instructions: Body
    materials_needed: list[Line] = Field(default_factory=list, max_length=8)
    debrief: Line


class ActivitySet(Strict):
    activities: list[Activity] = Field(min_length=1, max_length=6)


# ---- recap -------------------------------------------------------------------

class Recap(Strict):
    points: list[Line] = Field(min_length=1, max_length=10)
    questions_to_ask: list[Line] = Field(default_factory=list, max_length=6)
    bridge_to_today: Body


# ---- assignment --------------------------------------------------------------

class AssignmentQuestion(Strict):
    question: Body
    marks: int = Field(ge=1, le=50)
    expected_answer: str | None = Field(default=None, max_length=3000)


class Assignment(Strict):
    title: Heading
    instructions: Body
    questions: list[AssignmentQuestion] = Field(min_length=1, max_length=20)
    total_marks: int = Field(ge=1, le=500)
    submission_guidance: str | None = Field(default=None, max_length=1000)
    rubric: list[Line] = Field(default_factory=list, max_length=10)


MATERIAL_SCHEMAS: dict[str, type[BaseModel]] = {
    # teaching_pdf is absent on purpose: it is assembled from several model calls by
    # `app.ai.materials.teaching_document`, not validated from one response, so it has
    # no single-shot schema to look up here.
    "notes": TeachingNotes,
    # The deck is validated as a DeckPlan (app.schemas.deck) by its own planner;
    # DeckSpec remains only so decks stored in the previous format still load.
    "examples": ExampleSet,
    "practice": PracticeSet,
    "activities": ActivitySet,
    "recap": Recap,
    "assignment": Assignment,
}


# ---- API responses -----------------------------------------------------------

class MaterialResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    planned_class_id: UUID
    kind: MaterialKind
    status: Literal["pending", "generating", "ready", "failed"]
    error: str | None
    model: str | None
    provider: str | None
    prompt_version: str | None
    generated_at: datetime | None
    created_at: datetime
    updated_at: datetime
    content: dict | None = None
    # True when a file was produced and can be downloaded, e.g. the .pptx. The path
    # itself is never returned: it is a server path and no client has any use for it.
    has_file: bool = False


class MaterialSummary(BaseModel):
    """The state of one material kind, for listing a class's materials cheaply."""

    kind: MaterialKind
    status: Literal["pending", "generating", "ready", "failed", "absent"]
    error: str | None = None
    generated_at: datetime | None = None
    has_file: bool = False
