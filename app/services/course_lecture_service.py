"""A lecture across several notes, delivered in the time the student has.

`lecture_script_service` teaches one note. This teaches a stretch of a course — the
module a note belongs to, or everything up to it — in half an hour, or whatever the
student asked for.

## Why this is many model calls and not one

A thirty-minute lecture is about 4,500 spoken words. Across eleven notes the prompt
alone would carry some 30,000 tokens of source and the answer another 6,000, which is
past the completion limit the deck planner already has to ration, and a single failure
would lose the whole lecture.

So each source note is written separately, to a **word budget**, and the parts are
stitched. That buys three things beyond fitting:

* **The length is arithmetic, not hope.** The minutes are shared out by largest
  remainder before anything is generated, so the parts add up to what was asked for.
* **Every anchor keeps its existing guarantee.** Each part is validated by
  `validate_script` against its own note, unchanged, before it is prefixed and merged.
  Nothing here relaxes the rule that a beat must point at something real.
* **One bad part is one bad part.** A note that fails is reported and skipped rather
  than taking the other ten with it.

## How a beat knows which note it belongs to

Anchors inside one note are relative to that note (`section:2.formula:0`). In a combined
lecture every anchor is prefixed with its source's position — `n3:section:2.formula:0` —
and `sources[3]` says which note that is. The player splits on the first colon to decide
what to scroll to. `split_anchor` is the only thing that knows this encoding.
"""
import json
import logging
from datetime import UTC, datetime
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.llm.llm_client import ai_failure_detail, llm_client
from app.core.constants import NoteStatus, UserRole
from app.models.course_lecture_script import (
    ALL_PREVIOUS, MAX_MINUTES, MIN_MINUTES, MODULE, SCOPES, THIS_NOTE,
    CourseLectureScript,
)
from app.models.lecture import Lecture
from app.models.note import Note
from app.models.teaching_plan import PlannedClass
from app.models.user import User
from app.schemas.lecture_script import GeneratedLectureScript
from app.services.course_modules import course_modules
from app.services.lecture_script_service import (
    DEFAULT_LANGUAGE, DEFAULT_STYLE, LANGUAGES, STYLES, WORDS_PER_MINUTE,
    build_prompt, estimate_seconds, validate_script, words,
)
from app.services.tutor_service import teaching_order

logger = logging.getLogger(__name__)

# A part shorter than this is not worth a model call: the beats come out as a sentence
# apiece and the lecture stutters from note to note. Short sources are merged into
# their neighbour instead.
MIN_PART_MINUTES = 3

# How many sources one lecture may speak from. Past this the stitching is longer than
# the student's attention, and the generation is a dozen model calls.
MAX_SOURCES = 12


def split_anchor(anchor: str) -> tuple[int | None, str]:
    """`n3:section:2` -> (3, 'section:2'). Anything unprefixed -> (None, anchor).

    The only place the prefix encoding is read. The player's own splitter mirrors it.
    """
    if not isinstance(anchor, str) or not anchor.startswith("n"):
        return None, anchor
    head, _, rest = anchor.partition(":")
    try:
        return int(head[1:]), rest
    except ValueError:
        return None, anchor


def prefix(anchor: str, index: int) -> str:
    return f"n{index}:{anchor}"


def allocate_minutes(count: int, total: int) -> list[int]:
    """Share `total` minutes between `count` parts, losing nothing to rounding.

    Largest remainder, the same rule the teaching planner uses for class minutes: every
    part gets its whole share, and the minutes left over go to the parts that were cut
    hardest. The result always sums to `total`, which is the point — a student who asked
    for thirty minutes should not be given twenty-seven.
    """
    if count <= 0:
        return []
    if count == 1:
        return [total]
    exact = total / count
    floors = [int(exact)] * count
    left = total - sum(floors)
    # Every part's remainder is identical here, so the spare minutes go to the earliest
    # parts — which are the ones a student hears while still paying attention.
    for i in range(left):
        floors[i % count] += 1
    return floors


# ---- which notes a lecture speaks from ---------------------------------------


def _course_notes(db: Session, course_id: UUID, user: User) -> list[dict]:
    """Every note of this course the asker may hear, in teaching order."""
    rows = db.execute(
        select(Lecture, Note)
        .join(Note, Note.lecture_id == Lecture.id)
        .where(Lecture.course_id == course_id, Note.status == NoteStatus.APPROVED)
    ).all()
    class_ids = {lecture.planned_class_id for lecture, _ in rows
                 if getattr(lecture, "planned_class_id", None)}
    classes = {item.id: item for item in db.scalars(
        select(PlannedClass).where(PlannedClass.id.in_(class_ids)))} if class_ids else {}

    def key(row):
        lecture, note = row
        return teaching_order(lecture, note,
                              classes.get(getattr(lecture, "planned_class_id", None)))

    out = []
    for number, (lecture, note) in enumerate(sorted(rows, key=key), start=1):
        out.append({"number": number, "note": note, "lecture": lecture,
                    "title": note.title or lecture.title})
    return out


def _module_note_ids(db: Session, course_id: UUID, user: User,
                     note_id: UUID) -> set[UUID] | None:
    """The ids of every note in the same syllabus module as this one.

    Returns None when the course has no confirmed syllabus to group by, so the caller
    can fall back rather than silently lecturing on one note and calling it a module.
    """
    try:
        modules = course_modules(db, course_id, user).get("modules") or []
    except Exception:
        logger.info("No module structure for course %s; module scope unavailable",
                    course_id)
        return None
    for unit in modules:
        ids = {UUID(str(item["note_id"])) for item in (unit.get("classes") or [])
               if item.get("note_id")}
        if note_id in ids:
            return ids
    return None


def resolve_sources(db: Session, note: Note, course_id: UUID, user: User,
                    scope: str) -> list[dict]:
    """The notes this lecture speaks from, in teaching order, newest last.

    A scope that cannot be honoured is refused rather than quietly narrowed: a student
    who asked for the module and was given one note would not know the difference.
    """
    everything = _course_notes(db, course_id, user)
    here = next((item for item in everything if item["note"].id == note.id), None)
    if here is None:
        # The student's own note is not in the approved set — it is a draft, or
        # withdrawn. Nothing to lecture from but itself.
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "These notes are not published yet, so there is no lecture to build from.")

    if scope == THIS_NOTE:
        return [here]

    if scope == ALL_PREVIOUS:
        chosen = [item for item in everything if item["number"] <= here["number"]]
    else:
        ids = _module_note_ids(db, course_id, user, note.id)
        if ids is None:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "This course has no confirmed syllabus yet, so its classes are not "
                "grouped into modules. Ask for this class, or for everything so far.")
        chosen = [item for item in everything if item["note"].id in ids]

    if not chosen:
        chosen = [here]
    if len(chosen) > MAX_SOURCES:
        # Keep the most recent, which is what a student revising is nearest to, and
        # always keep the one they started from.
        chosen = chosen[-MAX_SOURCES:]
        if all(item["note"].id != note.id for item in chosen):
            chosen = chosen[1:] + [here]
    return chosen


# ---- writing it --------------------------------------------------------------


def _budget_rule(minutes: int) -> str:
    """What to tell the model about length, in its own terms."""
    budget = minutes * WORDS_PER_MINUTE
    # Measured: told only a total, the model produces the right number of beats at
    # roughly 23 words each and lands a third short. Naming the words *per beat* is
    # what actually moves the length, because a beat is the unit it writes in.
    beats = max(6, round(budget / 38))
    return (
        f"- LENGTH: this part must last about {minutes} minutes spoken aloud — "
        f"roughly {budget} words of speech in total. Aim for about {beats} beats of "
        f"roughly 35 to 45 words each: two full sentences per beat, not one short "
        f"one. A beat of ten words makes the lecture a third too short."
        f"{chr(10)}- Do not pad to reach the length. If these notes do not hold "
        f"{minutes} minutes of real teaching, teach them properly and stop."
    )


def _recap(done: list[tuple[str, "GeneratedLectureScript"]], limit: int = 3) -> str:
    """What the student has already been told, in the lecture's own words.

    Telling a model it is "part 3 of 7" makes continuity a claim; this makes it a
    fact. Each later part is handed the ground already covered and the last few
    lines actually spoken, so it can pick the thread up where the previous part
    dropped it instead of re-introducing the subject or contradicting it.

    Deliberately small — titles plus the closing few beats, not the whole script.
    A full carry-forward would grow quadratically across a twelve-part lecture and
    cost more in tokens than the lecture itself.
    """
    if not done:
        return ""
    newline = chr(10)
    covered = []
    for class_title, script in done:
        titles = ", ".join(chapter.title for chapter in script.chapters)
        covered.append(f"  - {class_title}: {titles}")
    spoken: list[str] = []
    for chapter in reversed(done[-1][1].chapters):
        for item in reversed(chapter.beats):
            spoken.append(item.speech)
            if len(spoken) >= limit:
                break
        if len(spoken) >= limit:
            break
    tail = " ".join(reversed(spoken))
    return (
        f"{newline}What the student has already heard in this lecture:{newline}"
        + newline.join(covered)
        + f"{newline}The last thing you said to them was: {json.dumps(tail[:700])}"
    )


def _part_prompt(content: dict, style: str, language: str, minutes: int,
                 position: int, total: int, title: str, recap: str = "") -> str:
    """The per-note prompt: the existing one, plus where it sits and how long.

    Reusing `build_prompt` is deliberate: the anchor rules, the style and the language
    instruction are defined once, and a change there reaches both kinds of lecture.
    """
    base = build_prompt(content, style, language)
    newline = chr(10)
    if total == 1:
        where = ""
    elif position == 1:
        where = (f"{newline}This is part 1 of {total} in a longer revision lecture, on "
                 f"'{title}'. Open the whole lecture, then teach this part. Do not "
                 f"close it: {total - 1} more parts follow.")
    elif position == total:
        where = (f"{newline}This is the last part ({position} of {total}) of a revision "
                 f"lecture, on '{title}'. Close the whole lecture at the end, tying "
                 f"the parts together rather than only this one.")
    else:
        where = (f"{newline}This is part {position} of {total} of a revision lecture, on "
                 f"'{title}'. Do not close the lecture: more parts follow.")
    if recap:
        where += recap
    prompt = f"{base}{where}{newline}{_budget_rule(minutes)}"
    if recap:
        # Last line of the prompt on purpose. Placed before the note's sections it
        # was ignored — the model followed the rule block above it and opened part 2
        # cold ("Dynamic Programming means...") as if nothing had been said yet.
        prompt += (
            f"{newline}- CARRY ON: your very FIRST beat must open by connecting what "
            f"you are about to teach to the last thing you said to the student, "
            f"quoted above. Name the link out loud — 'we saw that the greedy choice "
            f"failed here, so now...'. Do not introduce this topic as if it were new, "
            f"and do not repeat ground already covered."
        )
    return prompt


def _write_part(note: Note, style: str, language: str, minutes: int,
                position: int, total: int, title: str,
                recap: str = "") -> GeneratedLectureScript:
    """One model call for one note. Raises if the answer is not usable."""
    content = note.content if isinstance(note.content, dict) else {}
    if not (content.get("sections") or []):
        raise ValueError("these notes have no sections to lecture from")
    # Roughly the words asked for, plus room for the JSON around them. Capped so one
    # long part cannot exhaust the provider's per-minute budget on its own.
    limit = min(8000, max(2000, minutes * WORDS_PER_MINUTE * 2))
    raw = llm_client.generate_content(
        prompt=_part_prompt(content, style, language, minutes, position, total,
                            title, recap),
        max_retries=1, request_timeout=90, groq_completion_limit=limit,
        local_fallback=False,
    )
    part = GeneratedLectureScript.model_validate(raw)
    # The existing guarantee, unchanged: every anchor must exist in *this* note.
    validate_script(part, content, language)
    return part


def _merge(parts: list[tuple[int, GeneratedLectureScript]]) -> dict:
    """Stitch validated parts into one script, prefixing every anchor with its source.

    The opening is the first part's and the closing the last part's, both already
    written knowing where they sat. Nothing new is composed here, so the merge cannot
    introduce a sentence no model wrote and no validator saw.
    """
    chapters: list[dict] = []
    for index, part in parts:
        for chapter in part.chapters:
            item = chapter.model_dump(mode="json")
            item["anchor"] = prefix(item["anchor"], index)
            item["source"] = index
            for beat in item.get("beats") or []:
                beat["anchor"] = prefix(beat["anchor"], index)
                beat["source"] = index
            chapters.append(item)
    opening = parts[0][1].opening
    # Only the final part may close the lecture. An earlier part's closing is by
    # construction about what comes *next* — "be ready for the next lecture on
    # dynamic programming" — so reusing it as the ending tells the student to go
    # and learn the thing they have just spent half an hour on.
    closing = parts[-1][1].closing
    return {"opening": opening, "closing": closing, "chapters": chapters}


def _spoken_seconds(chapters: list[dict]) -> int:
    """How long the merged script takes to speak, by the same rule as one note."""
    spoken = pauses = 0.0
    for chapter in chapters:
        for beat in chapter.get("beats") or []:
            spoken += len(words(beat.get("speech") or ""))
            pauses += float(beat.get("pause_after") or 0)
    return int(round(spoken / WORDS_PER_MINUTE * 60 + pauses))


def checked_request(scope: str, minutes: int, style: str,
                    language: str) -> tuple[str, int, str, str]:
    if scope not in SCOPES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            f"Scope must be one of: {', '.join(SCOPES)}")
    if not MIN_MINUTES <= minutes <= MAX_MINUTES:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"Ask for between {MIN_MINUTES} and {MAX_MINUTES} minutes.")
    return (scope, int(minutes),
            style if style in STYLES else DEFAULT_STYLE,
            language if language in LANGUAGES else DEFAULT_LANGUAGE)


def generate(db: Session, note: Note, course_id: UUID, user: User, scope: str,
             minutes: int, style: str = DEFAULT_STYLE,
             language: str = DEFAULT_LANGUAGE) -> CourseLectureScript:
    """Write the lecture and store it, or raise without storing anything."""
    scope, minutes, style, language = checked_request(scope, minutes, style, language)
    sources = resolve_sources(db, note, course_id, user, scope)

    # Short parts stutter, so fewer, longer parts beat more, shorter ones.
    usable = max(1, min(len(sources), minutes // MIN_PART_MINUTES))
    if usable < len(sources):
        # Keep the ones nearest the student, and the note they started from.
        sources = sources[-usable:]
    budgets = allocate_minutes(len(sources), minutes)
    title = str(note.title or "this course")

    parts: list[tuple[int, GeneratedLectureScript]] = []
    # What has actually been said so far, in order, for the next part to continue
    # from. Built as the lecture is written, which is why the parts are sequential.
    told: list[tuple[str, GeneratedLectureScript]] = []
    skipped: list[str] = []
    for index, (item, part_minutes) in enumerate(zip(sources, budgets)):
        try:
            written = _write_part(
                item["note"], style, language, part_minutes,
                index + 1, len(sources), title, _recap(told))
            parts.append((index, written))
            told.append((item["title"], written))
        except Exception as exc:
            # One note that will not lecture does not cost the student the other ten.
            logger.warning("Lecture part %s/%s failed for note %s (%s): %s",
                           index + 1, len(sources), item["note"].id,
                           type(exc).__name__, exc)
            skipped.append(item["title"])

    if not parts:
        db.rollback()
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            ai_failure_detail(RuntimeError("no part could be written"),
                              "Could not write this lecture. Try again."))

    merged = _merge(parts)
    kept = {index for index, _ in parts}
    stored_sources = [
        {
            "note_id": str(item["note"].id),
            "revision": (item["note"].updated_at or datetime.now(UTC)).isoformat(),
            "title": item["title"],
            "number": item["number"],
            "spoken": index in kept,
        }
        for index, item in enumerate(sources)
    ]

    existing = db.scalar(select(CourseLectureScript).where(
        CourseLectureScript.note_id == note.id,
        CourseLectureScript.scope == scope,
        CourseLectureScript.target_minutes == minutes,
        CourseLectureScript.style == style,
        CourseLectureScript.language == language))
    if existing is None:
        existing = CourseLectureScript(note_id=note.id, course_id=course_id,
                                       scope=scope, target_minutes=minutes,
                                       style=style, language=language)
        db.add(existing)
    existing.sources = stored_sources
    existing.opening = merged["opening"]
    existing.closing = merged["closing"]
    existing.chapters = merged["chapters"]
    existing.beats = sum(len(c.get("beats") or []) for c in merged["chapters"])
    existing.estimated_seconds = _spoken_seconds(merged["chapters"])
    db.commit()
    db.refresh(existing)
    if skipped:
        logger.info("Lecture for note %s skipped %s source(s): %s",
                    note.id, len(skipped), "; ".join(skipped))
    return existing


def existing_lecture(db: Session, note_id: UUID, scope: str, minutes: int,
                     style: str, language: str) -> CourseLectureScript | None:
    return db.scalar(select(CourseLectureScript).where(
        CourseLectureScript.note_id == note_id,
        CourseLectureScript.scope == scope,
        CourseLectureScript.target_minutes == minutes,
        CourseLectureScript.style == style,
        CourseLectureScript.language == language))


def is_stale(db: Session, script: CourseLectureScript) -> bool:
    """Has anything it was built from changed since it was written?

    True when a source note has been edited, withdrawn, or deleted. A lecture whose
    sources have moved is still playable — the player says so rather than refusing —
    but the student is told before they spend half an hour on it.
    """
    for item in script.sources or []:
        note = db.get(Note, UUID(str(item["note_id"])))
        if note is None or note.status != NoteStatus.APPROVED:
            return True
        written = item.get("revision")
        current = note.updated_at
        if written and current is not None:
            try:
                if current > datetime.fromisoformat(str(written)):
                    return True
            except ValueError:
                return True
    return False


def describe(script: CourseLectureScript, stale: bool) -> dict:
    return {
        "id": script.id,
        "note_id": script.note_id,
        "course_id": script.course_id,
        "scope": script.scope,
        "target_minutes": script.target_minutes,
        "style": script.style,
        "language": script.language,
        "sources": script.sources,
        "opening": script.opening,
        "closing": script.closing,
        "chapters": script.chapters,
        "beats": script.beats,
        "estimated_seconds": script.estimated_seconds,
        "stale": stale,
        "generated_at": script.updated_at or script.created_at,
    }
