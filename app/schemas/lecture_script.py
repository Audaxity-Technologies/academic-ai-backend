"""A lecture script: what a teacher says while the notes move underneath it.

The point of this shape is the difference between *reading* notes aloud and *teaching
from* them. A beat is one thing the teacher says while pointing at one thing on screen.
It carries the anchor of the element it is about, so the note can scroll to it, highlight
it and reveal its diagram exactly as the sentence lands.

Every anchor is validated against the note before a script is stored. A beat that points
at a section, formula or diagram which does not exist would scroll the reader to nothing,
so it is refused rather than persisted — the same rule the rest of Minutes applies to
citations.

`speech` is written to be spoken. It is never the note's own prose: that is already on
screen, and hearing it read back is what makes narrated slides unbearable. It explains,
points, warns and asks.
"""
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    BaseModel, ConfigDict, Field, StringConstraints, field_validator,
    model_validator,
)

# What the note should do while a beat is spoken.
BeatAction = Literal[
    # Scroll the anchor into view and mark it as the thing being taught.
    "focus",
    # Draw a diagram in, as a teacher would while talking.
    "reveal",
    # Point inside the focused element: one formula, one bullet, one definition.
    "point",
    # Say something without moving anything — an aside, a warning, a question.
    "aside",
]

# Why this beat exists, which drives how the player styles it.
BeatIntent = Literal[
    "introduce", "explain", "emphasise", "warn", "example", "question", "recap",
]

SpeechText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1,
                                              max_length=1200)]
AnchorText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1,
                                              max_length=80)]
ShortPhrase = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1,
                                               max_length=120)]


# A beat's action and intent are hints about how to present it, not claims about the
# note. A model that answers "explain term" instead of "explain" has still said
# something usable, so the nearest legal value is taken. Anchors get none of this
# latitude: they name a real element, and a wrong one is refused outright.
ACTION_ALIASES = {
    "show": "focus", "display": "focus", "highlight": "focus", "scroll": "focus",
    "draw": "reveal", "show diagram": "reveal", "animate": "reveal",
    "indicate": "point", "pointat": "point", "point at": "point", "emphasise": "point",
    "note": "aside", "remark": "aside", "warn": "aside", "comment": "aside",
}
INTENT_ALIASES = {
    "intro": "introduce", "introduction": "introduce", "setup": "introduce",
    "define": "explain", "definition": "explain", "describe": "explain",
    "emphasize": "emphasise", "stress": "emphasise", "important": "emphasise",
    "warning": "warn", "caution": "warn", "correct": "warn", "mistake": "warn",
    "misconception": "warn", "error": "warn",
    "worked example": "example", "illustrate": "example",
    "ask": "question", "check": "question", "prompt": "question",
    "summary": "recap", "summarise": "recap", "conclude": "recap", "review": "recap",
}


def _nearest(value, allowed, aliases, fallback):
    """Map a loose value onto an allowed one, or fall back to a safe default."""
    if not isinstance(value, str):
        return fallback
    cleaned = value.strip().lower().replace("_", " ")
    if cleaned in allowed:
        return cleaned
    if cleaned in aliases:
        return aliases[cleaned]
    # A phrase such as "correct a common error" contains the word that names it.
    for word in cleaned.split():
        if word in allowed:
            return word
        if word in aliases:
            return aliases[word]
    for key, mapped in aliases.items():
        if key in cleaned:
            return mapped
    return fallback


class LectureBeat(BaseModel):
    """One sentence or two, aimed at one element of the note."""

    # Where in the note this beat is about. Resolved against the note's own structure:
    #   title | summary | objective:N | section:N | section:N.formula:M
    #   section:N.diagram | section:N.definition:M | section:N.example:M
    #   section:N.misconception:M | qa:N | revision
    anchor: AnchorText
    action: BeatAction = "focus"
    intent: BeatIntent = "explain"
    # What the teacher says. Spoken, not read off the page.
    speech: SpeechText
    # Words within `speech` to stress. The player raises them in the captions and the
    # voice where the engine supports it.
    emphasis: list[ShortPhrase] = Field(default_factory=list, max_length=6)
    # Seconds of silence after this beat, for a point to land.
    pause_after: float = Field(default=0.0, ge=0.0, le=4.0)

    @field_validator("action", mode="before")
    @classmethod
    def _coerce_action(cls, value):
        return _nearest(value, {"focus", "reveal", "point", "aside"},
                        ACTION_ALIASES, "focus")

    @field_validator("intent", mode="before")
    @classmethod
    def _coerce_intent(cls, value):
        return _nearest(
            value,
            {"introduce", "explain", "emphasise", "warn", "example", "question",
             "recap"},
            INTENT_ALIASES, "explain")

    @field_validator("emphasis", mode="before")
    @classmethod
    def _coerce_emphasis(cls, value):
        """A single phrase, an empty string or nothing all mean the same list."""
        if value in (None, "", []):
            return []
        if isinstance(value, str):
            return [value]
        if isinstance(value, (list, tuple)):
            return [str(item) for item in value if str(item).strip()][:6]
        return []

    @field_validator("pause_after", mode="before")
    @classmethod
    def _coerce_pause(cls, value):
        """Models answer this with booleans and words as readily as numbers."""
        if isinstance(value, bool):
            return 0.8 if value else 0.0
        if value in (None, ""):
            return 0.0
        try:
            return max(0.0, min(4.0, float(value)))
        except (TypeError, ValueError):
            return 0.0


class LectureChapter(BaseModel):
    """A run of beats the student can jump between, usually one note section."""

    title: ShortPhrase
    anchor: AnchorText
    beats: list[LectureBeat] = Field(min_length=1, max_length=40)


class GeneratedLectureScript(BaseModel):
    """What the model returns, before anchors are checked against the note."""

    opening: SpeechText
    chapters: list[LectureChapter] = Field(min_length=1, max_length=20)
    closing: SpeechText | None = None

    @field_validator("opening", "closing", mode="before")
    @classmethod
    def _speech_out_of_a_beat(cls, value):
        """Accept a beat, or a list of them, where a plain sentence was asked for.

        The prompt surrounds these two fields with beat objects, and the model
        reliably returns `opening` as `{anchor, action, intent, speech, …}` rather
        than a sentence. The words it wrote are correct and are sitting in `speech`;
        only the wrapper is wrong, so unwrapping it is reading what the model said,
        not inventing anything.

        Unlike an anchor, nothing here can point the reader at the wrong element —
        the opening and closing are spoken over the title and the revision summary —
        so coercing is safe in a way that coercing an anchor would not be.
        """
        def spoken(item):
            if isinstance(item, dict):
                return str(item.get("speech") or item.get("text") or "").strip()
            return str(item).strip() if item is not None else ""

        if isinstance(value, dict):
            return spoken(value) or None
        if isinstance(value, list):
            # Several beats where one sentence belonged: say them in order.
            joined = " ".join(part for part in (spoken(item) for item in value) if part)
            return joined or None
        return value

    @model_validator(mode="after")
    def within_budget(self):
        total = sum(len(chapter.beats) for chapter in self.chapters)
        if total > 120:
            raise ValueError("Script is too long to be one sitting")
        return self


class LectureScriptResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    note_id: UUID
    # Which note revision this was written for. A note edited afterwards makes the
    # script stale, which the player says rather than silently narrating the old text.
    note_revision: datetime
    language: str = "en-IN"
    stale: bool = False
    voice_hint: str | None = None
    opening: str
    chapters: list[LectureChapter]
    closing: str | None
    beats: int
    estimated_seconds: int
    created_at: datetime


# Languages a lecture can be delivered in. The note stays as written; only the
# spoken explanation changes. Chosen for the classrooms this product serves first,
# plus the languages the local voice engine can actually speak.
LectureLanguage = Literal[
    "en-IN", "en-US", "en-GB", "hi", "bn", "ta", "te", "mr", "gu", "kn", "ml", "pa",
    "ur", "es", "fr", "de", "pt-BR", "ar", "zh", "ja",
]


class LectureScriptRequest(BaseModel):
    """How to pitch the lecture. Defaults suit the student's own stated preference."""

    # Reuses the tutor's explanation styles so one preference drives both.
    style: Literal["beginner", "detailed", "exam_oriented", "example_based"] | None = None
    # What the teacher speaks. The notes on screen are not translated.
    language: LectureLanguage | None = None
    # Regenerate even if a script already exists for this revision.
    refresh: bool = False


# ---- a lecture across several notes ------------------------------------------
# The same beats and anchors, but spanning a stretch of a course instead of one
# note. Every anchor carries its source's position as an `n{i}:` prefix, so the
# player can tell which note to scroll to; `sources[i]` says which note that is.


class LectureSource(BaseModel):
    """One note a combined lecture speaks from, and where it sits in the course."""

    note_id: UUID
    title: str | None = None
    # Its place in teaching order, so the player can say "Lecture 4 of this module".
    number: int = 0
    revision: str | None = None
    # False when this note was reached but could not be lectured from. Shown to the
    # student rather than hidden: a lecture that quietly skipped a class is worse
    # than one that says which class it skipped.
    spoken: bool = True


class CourseLectureRequest(BaseModel):
    """What the student asked for: how much of the course, and how long they have."""

    # How far back to teach from. "this" is the note alone, "module" its syllabus
    # unit, "all_previous" everything up to and including it.
    scope: Literal["this", "module", "all_previous"] = "module"
    # The student's own constraint — "half an hour on this module".
    target_minutes: int = Field(default=30, ge=5, le=120)
    style: Literal["beginner", "detailed", "exam_oriented", "example_based"] | None = None
    language: LectureLanguage | None = None
    refresh: bool = False


class CourseLectureResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    note_id: UUID
    course_id: UUID
    scope: str
    target_minutes: int
    style: str
    language: str
    sources: list[LectureSource]
    opening: str
    closing: str | None = None
    # Chapters are returned as written rather than re-validated here: their anchors
    # carry the `n{i}` prefix, which `LectureChapter` has no idea about.
    chapters: list[dict]
    beats: int
    estimated_seconds: int
    stale: bool = False
    generated_at: datetime
