"""Turning a set of notes into a lecture the notes can perform.

The difference this module exists for: a narrated document reads its own text aloud,
which is worse than reading it yourself. A lecture *teaches from* the document — it
points at things, expands on them, warns you about the bit everyone gets wrong, and
leaves the reading to your eyes.

So a script is a list of beats, each aimed at one element of the note by anchor. The
player scrolls to that element, marks it, reveals its diagram, and speaks the beat. The
note moves itself while someone explains it.

Two rules are enforced here rather than hoped for.

**Every anchor must exist.** `resolve_anchor` is the only thing that decides what an
anchor means, and a script whose beats point at a section, formula or diagram the note
does not contain is refused rather than stored. A beat pointing at nothing would scroll
the reader to nothing.

**The script must not be the note.** A generated beat whose speech is largely copied from
the text it points at is rejected, because that is the failure mode the whole feature
exists to avoid. `echoes_source` measures it.
"""
import json
import logging
import re
from datetime import UTC, datetime
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select

from app.ai.llm.llm_client import ai_failure_detail, llm_client
from app.models.lecture_script import NoteLectureScript
from app.schemas.lecture_script import GeneratedLectureScript

logger = logging.getLogger(__name__)

DEFAULT_STYLE = "detailed"
DEFAULT_LANGUAGE = "en-IN"

# What to call each language to the model, and how to pitch the register. The notes on
# screen are never translated — only the spoken explanation changes — so each entry says
# so, or a model will start quoting translated headings the student cannot see.
LANGUAGES = {
    "en-IN": "Indian English, as a teacher in an Indian classroom speaks it",
    "en-US": "American English",
    "en-GB": "British English",
    "hi": "Hindi (Devanagari script)",
    "bn": "Bengali",
    "ta": "Tamil",
    "te": "Telugu",
    "mr": "Marathi",
    "gu": "Gujarati",
    "kn": "Kannada",
    "ml": "Malayalam",
    "pa": "Punjabi (Gurmukhi script)",
    "ur": "Urdu",
    "es": "Spanish",
    "fr": "French",
    "de": "German",
    "pt-BR": "Brazilian Portuguese",
    "ar": "Arabic",
    "zh": "Mandarin Chinese (Simplified)",
    "ja": "Japanese",
}

# Languages where a teacher would naturally keep technical terms in English rather than
# translate them. Saying "transitive dependency" in the middle of a Hindi sentence is
# what a real lecturer does; inventing a Hindi calque for it is not.
KEEP_TERMS_IN_ENGLISH = frozenset({
    "hi", "bn", "ta", "te", "mr", "gu", "kn", "ml", "pa", "ur",
})
STYLES = {
    "beginner": "Pitch it at someone meeting this for the first time. Define a term "
                "before you use it. Short sentences.",
    "detailed": "Pitch it at a student who wants the reasoning, not just the result.",
    "exam_oriented": "Pitch it at someone sitting an exam on this next week. Say where "
                     "marks are lost.",
    "example_based": "Teach through the worked examples and analogies on the page.",
}

# Roughly how fast a lecturing voice moves, used to estimate length. Speech synthesis
# runs at the listener's chosen rate, so this is a guide for the progress bar, not a
# promise about duration.
WORDS_PER_MINUTE = 150

# A beat whose speech overlaps the note text it points at by more than this is reading
# rather than teaching.
MAX_SOURCE_OVERLAP = 0.6
MIN_OVERLAP_WORDS = 8

STOP_WORDS = frozenset("""
a an the and or but if then than that this these those is are was were be been being of
in on at to for from with without by as it its into over under about between can could
may might must shall should will would do does did not no nor so such there their them
they we you your our i
""".split())


def words(text) -> list[str]:
    if not isinstance(text, str):
        return []
    return re.findall(r"[a-z0-9]+", text.casefold())


def meaningful(text) -> set[str]:
    return {word for word in words(text) if len(word) > 2 and word not in STOP_WORDS}


# --- Anchors ---------------------------------------------------------------------------

def anchor_targets(content: dict) -> dict[str, str]:
    """Every anchor this note offers, mapped to the text it points at.

    This is the single definition of what an anchor means. The generator is given these
    keys, the validator checks against them, and the player resolves the same strings in
    the DOM, so the three cannot drift apart.
    """
    targets: dict[str, str] = {}
    if not isinstance(content, dict):
        return targets

    targets["title"] = str(content.get("title") or "")
    targets["summary"] = str(content.get("summary") or "")
    for index, objective in enumerate(content.get("learning_objectives") or []):
        targets[f"objective:{index}"] = str(objective)

    for index, section in enumerate(content.get("sections") or []):
        if not isinstance(section, dict):
            continue
        base = f"section:{index}"
        targets[base] = f"{section.get('heading') or ''} {section.get('explanation') or ''}"
        for position, formula in enumerate(section.get("formulas") or []):
            targets[f"{base}.formula:{position}"] = str(formula)
        diagram = section.get("diagram") or {}
        if isinstance(diagram, dict) and diagram.get("mermaid_code"):
            targets[f"{base}.diagram"] = str(diagram.get("mermaid_code"))
        for position, definition in enumerate(section.get("definitions") or []):
            if isinstance(definition, dict):
                targets[f"{base}.definition:{position}"] = (
                    f"{definition.get('term') or ''} {definition.get('definition') or ''}")
        for position, example in enumerate(section.get("examples") or []):
            if isinstance(example, dict):
                targets[f"{base}.example:{position}"] = (
                    f"{example.get('description') or ''} "
                    f"{example.get('illustration') or ''}")
        for position, item in enumerate(section.get("instructor_emphasis") or []):
            # The teacher's own stress, which the lecture is told to build beats from.
            # It needs an anchor like everything else, or a beat about it points at
            # nothing.
            targets[f"{base}.emphasis:{position}"] = str(item)
        for position, item in enumerate(section.get("common_misconceptions") or []):
            targets[f"{base}.misconception:{position}"] = str(item)

    for index, pair in enumerate(content.get("questions_and_answers") or []):
        if isinstance(pair, dict):
            targets[f"qa:{index}"] = (f"{pair.get('question') or ''} "
                                      f"{pair.get('answer') or ''}")
    if content.get("revision_summary"):
        targets["revision"] = str(content["revision_summary"])
    return targets


def echoes_source(speech: str, source: str) -> bool:
    """Is this beat reading the note back instead of teaching from it?"""
    spoken = meaningful(speech)
    if len(spoken) < MIN_OVERLAP_WORDS:
        return False
    on_page = meaningful(source)
    if not on_page:
        return False
    shared = spoken & on_page
    return len(shared) / len(spoken) > MAX_SOURCE_OVERLAP


def estimate_seconds(script: GeneratedLectureScript) -> int:
    spoken = len(words(script.opening)) + len(words(script.closing or ""))
    pauses = 0.0
    for chapter in script.chapters:
        for beat in chapter.beats:
            spoken += len(words(beat.speech))
            pauses += beat.pause_after
    return int(spoken / WORDS_PER_MINUTE * 60 + pauses)


# Languages written in their own script, and the unicode range that proves a line is
# actually in them. A lecture in one of these can be checked mechanically: a line with
# none of these letters was not spoken in the language that was asked for.
#
# Latin-script languages (French, Spanish, Italian, Portuguese) are deliberately absent.
# "Standard form" is a legitimate French sentence fragment and no character test can tell
# a French lecture from an English one, so for those the prompt is the only control.
NATIVE_SCRIPTS = {
    "hi": ("ऀ", "ॿ"), "mr": ("ऀ", "ॿ"),
    "bn": ("ঀ", "৿"), "pa": ("਀", "੿"),
    "gu": ("઀", "૿"), "or": ("଀", "୿"),
    "ta": ("஀", "௿"), "te": ("ఀ", "౿"),
    "kn": ("ಀ", "೿"), "ml": ("ഀ", "ൿ"),
    "ur": ("؀", "ۿ"), "ar": ("؀", "ۿ"),
    "ja": ("぀", "ヿ"), "zh": ("一", "鿿"),
    "ko": ("가", "힯"), "ru": ("Ѐ", "ӿ"),
}


def written_in(text: str, language: str) -> bool | None:
    """Is this line actually in that language's script?

    `None` when the question cannot be answered mechanically — a Latin-script
    language, or a line that is all digits and symbols, like a spoken formula.
    """
    bounds = NATIVE_SCRIPTS.get(language)
    if bounds is None:
        return None
    low, high = bounds
    if any(low <= ch <= high for ch in text):
        return True
    # No native letters. That only means "not in this language" if there are actual
    # English *words* here. A spoken formula — "x = (-b ± √(b² - 4ac)) / (2a)" — is
    # full of Latin letters and says nothing about which language it was read in, so
    # single letters and two-letter fragments are not counted as words.
    words = re.findall(r"[A-Za-z]{3,}", text)
    return False if len(words) >= 2 else None


def validate_script(script: GeneratedLectureScript, content: dict,
                    language: str = DEFAULT_LANGUAGE) -> None:
    """Refuse a script that points at nothing, reads the page, or drops the language."""
    targets = anchor_targets(content)
    echoed = 0
    total = 0
    # Spoken lines, in the order a student hears them, for the language check below.
    spoken = [script.opening]
    for chapter in script.chapters:
        if chapter.anchor not in targets:
            raise ValueError(f"Chapter anchor '{chapter.anchor}' is not in these notes")
        for beat in chapter.beats:
            if beat.anchor not in targets:
                raise ValueError(f"Beat anchor '{beat.anchor}' is not in these notes")
            total += 1
            spoken.append(beat.speech)
            if echoes_source(beat.speech, targets[beat.anchor]):
                echoed += 1
    if script.closing:
        spoken.append(script.closing)
    if not total:
        raise ValueError("Script has no beats")

    # A lecture asked for in Hindi that speaks whole lines in English is the single
    # thing a student notices first, and it slipped past every other check: the
    # English lines were the note's own emphasis and misconception sentences, read
    # out verbatim, and too few of them to trip the echo guard above.
    checkable = [(line, written_in(line, language)) for line in spoken]
    judged = [native for _, native in checkable if native is not None]
    if judged:
        wrong = [line for line, native in checkable if native is False]
        # One stray line is a slip; a pattern means the language was not honoured.
        if len(wrong) / len(judged) > 0.1:
            raise ValueError(
                f"{len(wrong)} of {len(judged)} spoken lines are not in "
                f"{LANGUAGES.get(language, language)}, including: "
                f"{wrong[0][:80]!r}"
            )
    # One or two beats close to the text is fair — reading a formula aloud, for
    # instance. A script that is mostly the page is the thing being guarded against.
    if echoed / total > 0.4:
        raise ValueError("Script mostly reads the notes rather than teaching them")


# --- Generation ------------------------------------------------------------------------

def note_outline(content: dict) -> list[dict]:
    """The note as the model sees it: anchors, headings, and what is on the page."""
    outline = []
    for index, section in enumerate(content.get("sections") or []):
        if not isinstance(section, dict):
            continue
        outline.append({
            "anchor": f"section:{index}",
            "heading": section.get("heading"),
            "explanation": (section.get("explanation") or "")[:900],
            "formulas": [
                {"anchor": f"section:{index}.formula:{position}", "text": str(formula)}
                for position, formula in enumerate(section.get("formulas") or [])
            ],
            "has_diagram": bool((section.get("diagram") or {}).get("mermaid_code")),
            "diagram_anchor": (f"section:{index}.diagram"
                               if (section.get("diagram") or {}).get("mermaid_code")
                               else None),
            "definitions": [
                {"anchor": f"section:{index}.definition:{position}",
                 "term": item.get("term")}
                for position, item in enumerate(section.get("definitions") or [])
                if isinstance(item, dict)
            ],
            "examples": [
                {"anchor": f"section:{index}.example:{position}",
                 "description": (item.get("description") or "")[:200]}
                for position, item in enumerate(section.get("examples") or [])
                if isinstance(item, dict)
            ],
            # What the teacher stressed in the original lecture, and what students get
            # wrong. These are the most valuable lines in the whole note for a lecture.
            "emphasis": [
                {"anchor": f"section:{index}.emphasis:{position}", "text": str(item)}
                for position, item in enumerate(
                    section.get("instructor_emphasis") or [])
            ][:4],
            "misconceptions": [
                {"anchor": f"section:{index}.misconception:{position}",
                 "text": str(item)}
                for position, item in enumerate(
                    section.get("common_misconceptions") or [])
            ],
        })
    return outline


def language_instruction(language: str) -> str:
    """How to tell the model which language to teach in, and what not to translate."""
    name = LANGUAGES.get(language, LANGUAGES[DEFAULT_LANGUAGE])
    lines = [f"Speak entirely in {name}."]
    # The student is reading the English page while listening. Anchors and headings
    # must stay recognisable or the lecture and the page stop matching.
    lines.append(
        "The notes on screen are NOT translated. The student is reading them in "
        "their original language while listening to you, so when you name a "
        "heading, a term, a formula or a label that appears on the page, say that "
        "NAME as it is written there."
    )
    # The loophole that produced entirely-English beats: the model read the note's
    # emphasis and misconception sentences out verbatim, because they also "appear on
    # the page". Only short names carry over; whole sentences are explained.
    lines.append(
        f"That applies to short names only — never to whole sentences. The "
        f"teacher's emphasis points and the common misconceptions are written on "
        f"the page as English sentences; do NOT read them out in English. Say what "
        f"they mean, in {name}, in your own words. Every single line you speak must "
        f"be in {name}, including warnings, asides and the closing."
    )
    if language in KEEP_TERMS_IN_ENGLISH:
        lines.append(
            "Keep technical and subject-specific terms in English, as a teacher "
            "in this classroom would, and explain them in the surrounding "
            "sentence. Do not invent translations for established terms."
        )
    return (chr(10)).join(lines)


def build_prompt(content: dict, style: str,
                 language: str = DEFAULT_LANGUAGE) -> str:
    outline = note_outline(content)
    objectives = [
        {"anchor": f"objective:{index}", "text": str(item)}
        for index, item in enumerate(content.get("learning_objectives") or [])
    ]
    newline = chr(10)
    rules = newline.join([
        "- One beat says one thing about one anchor. Two sentences at most.",
        "- Do NOT read the page. The student can see it. Say what it means, why it is "
        "there, what it is for, what to watch out for.",
        "- Point at things the way a teacher does: 'look at the second term', 'notice "
        "what happens here', 'this is the step people skip'.",
        "- action must be exactly one of: focus, reveal, point, aside. Use reveal "
        "for the beat that introduces a diagram, point for a formula or a "
        "definition, aside for a warning, focus otherwise.",
        "- intent must be exactly one of: introduce, explain, emphasise, warn, "
        "example, question, recap. Use the word itself, not a description of it.",
        "- emphasis is an array of short phrases taken from your own speech, or an "
        "empty array. pause_after is a number of seconds between 0 and 4.",
        "- Turn each instructor emphasis into an 'emphasise' beat anchored to that "
        "emphasis, in the teacher's own stress.",
        "- Turn each misconception into a 'warn' beat: name the wrong idea, then correct "
        "it.",
        "- Walk a formula term by term rather than naming it.",
        "- Ask the occasional rhetorical question and leave a pause after it.",
        "- Use only the anchors supplied. Never invent one.",
        "- Plain spoken English. No markdown, no bullet characters, no stage "
        "directions.",
    ])
    return (
        "You are an experienced teacher delivering this lecture from your own notes, to "
        "a student who has the notes open in front of them. Write what you say out "
        f"loud.{newline}{STYLES.get(style, STYLES[DEFAULT_STYLE])}{newline}"
        f"{language_instruction(language)}{newline}"
        f"{newline}Rules:{newline}{rules}{newline}"
        # 'opening' and 'closing' are spelled out as plain strings because every
        # other field described here is a beat object, and without saying so the
        # model returns them as beats too and the whole script is rejected.
        f"{newline}Return JSON with exactly these three keys:{newline}"
        f"  'opening': a plain string, one or two sentences setting up the lesson. "
        f"Not an object, not an array — just the sentence.{newline}"
        f"  'chapters': an array, one per section, each an object with 'title' (a "
        f"plain string), the section's 'anchor' (a plain string), and 'beats', an "
        f"array of objects {{anchor, action, intent, speech, emphasis, pause_after}}."
        f"{newline}"
        f"  'closing': a plain string that sends the student off with what to do "
        f"next. Again a sentence, not an object.{newline}"
        f"{newline}Title: {json.dumps(content.get('title'))}"
        f"{newline}Summary: {json.dumps((content.get('summary') or '')[:600])}"
        f"{newline}Objectives: {json.dumps(objectives)}"
        f"{newline}Sections: {json.dumps(outline)[:9000]}"
    )


def generate_script(db, note, style: str,
                    language: str = DEFAULT_LANGUAGE) -> NoteLectureScript:
    """Write a lecture for this note and store it, or raise without storing anything."""
    style = style if style in STYLES else DEFAULT_STYLE
    language = language if language in LANGUAGES else DEFAULT_LANGUAGE
    content = note.content if isinstance(note.content, dict) else {}
    if not (content.get("sections") or []):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            "These notes have no sections to lecture from")
    try:
        raw = llm_client.generate_content(
            prompt=build_prompt(content, style, language),
            max_retries=1, request_timeout=60, groq_completion_limit=6000,
            local_fallback=False,
        )
        script = GeneratedLectureScript.model_validate(raw)
        validate_script(script, content, language)
    except HTTPException:
        raise
    except Exception as exc:
        db.rollback()
        # The reason, not just the type. A rejected script is the normal outcome of a
        # model naming an anchor that is not there or reading the page back, and an
        # operator cannot tell those apart from `ValueError` alone.
        logger.warning("Lecture script generation failed for note %s (%s): %s",
                       note.id, type(exc).__name__, exc)
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            ai_failure_detail(exc, "Could not write a lecture for these notes. Try again."),
        ) from exc

    existing = db.scalar(select(NoteLectureScript).where(
        NoteLectureScript.note_id == note.id, NoteLectureScript.style == style,
        NoteLectureScript.language == language))
    if existing is None:
        existing = NoteLectureScript(note_id=note.id, style=style,
                                     language=language)
        db.add(existing)
    existing.note_revision = note.updated_at or datetime.now(UTC)
    existing.opening = script.opening
    existing.closing = script.closing
    existing.chapters = [chapter.model_dump(mode="json")
                         for chapter in script.chapters]
    existing.beats = sum(len(chapter.beats) for chapter in script.chapters)
    existing.estimated_seconds = estimate_seconds(script)
    db.commit()
    db.refresh(existing)
    return existing


def existing_script(db, note_id: UUID, style: str,
                    language: str = DEFAULT_LANGUAGE) -> NoteLectureScript | None:
    return db.scalar(select(NoteLectureScript).where(
        NoteLectureScript.note_id == note_id,
        NoteLectureScript.style == (style if style in STYLES else DEFAULT_STYLE),
        NoteLectureScript.language == (language if language in LANGUAGES
                                      else DEFAULT_LANGUAGE)))


def is_stale(script: NoteLectureScript, note) -> bool:
    """Has the note changed since this lecture was written?"""
    if script.note_revision is None or note.updated_at is None:
        return False
    written = script.note_revision
    edited = note.updated_at
    if written.tzinfo is None:
        written = written.replace(tzinfo=UTC)
    if edited.tzinfo is None:
        edited = edited.replace(tzinfo=UTC)
    # A second of slack: the stamp is taken from the note's own row on write.
    return (edited - written).total_seconds() > 1


def describe(script: NoteLectureScript, note) -> dict:
    return {
        "id": script.id, "note_id": script.note_id,
        "note_revision": script.note_revision,
        "language": script.language or DEFAULT_LANGUAGE,
        "stale": is_stale(script, note),
        "voice_hint": None,
        "opening": script.opening, "chapters": script.chapters,
        "closing": script.closing, "beats": script.beats,
        "estimated_seconds": script.estimated_seconds,
        "created_at": script.created_at,
    }
