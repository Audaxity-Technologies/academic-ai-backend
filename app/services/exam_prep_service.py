"""The syllabus cut to fit the time a student has left, in their own words.

A student with a paper tomorrow does not read lecture by lecture. They say something
like "I have 5 hours, easy examples, all the important things, skip module 2", and what
they need back is one document, module by module, that fits in five hours.

**No model call, on purpose.** The detailed notes were already paid for when the lecture
was processed. Everything here is chosen from them, never rewritten, so asking again with
different wording costs nothing, answers at once, and cannot invent a formula the night
before a paper.

Two halves:

* `parse_request` reads the sentence with plain rules. It reports what it understood, and
  which words it could not place, because a student who is silently misread loses hours.
* `build_pack` spends the time. Every section starts at its shortest honest form and is
  then expanded while time remains, beginning with what the teacher stressed. What does
  not fit is named, never dropped quietly.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.user import User

# --- Reading the request ---------------------------------------------------------------

_NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
}
_NUM = r"(?:\d+(?:\.\d+)?|" + "|".join(_NUMBER_WORDS) + r")"
_HOURS_A_DAY = 3
MIN_MINUTES, MAX_MINUTES = 10, 60 * 60

_PARTS = {
    "examples": r"examples?|worked problems?|illustrations?",
    "formulas": r"formulae?s?|equations?",
    "definitions": r"definitions?|key terms?|terms|terminology",
    "mistakes": r"mistakes?|misconceptions?|errors|traps?|pitfalls?",
    "questions": r"questions?|quiz(?:zes)?|self[- ]?tests?",
}
_LABELS = {"examples": "examples", "formulas": "formulas", "definitions": "definitions",
           "mistakes": "common mistakes", "questions": "check questions"}
_NEGATION = r"(?:skip|without|except|excluding|no|not|leave out|ignore|don'?t need|dont want|don'?t want)"
_KNOWN = r"(?:already know|know|finished|done with|completed|done)"

_STOP = set("""a an the and or of for to in on with my me i is are be it this that all
everything syllabus course subject semester exam exams test paper whole full entire
please want need study prepare preparing cover give show teach explain about from have
only just focus mainly mostly more most important things stuff topics topic module
modules unit units chapter chapters easy simple short brief quick details detail
example examples formula formulas formulae equations definitions definition questions
question mistakes hour hours minute minutes day days parts part notes lecture lectures
revise revision revising some so can like also very but at as by into using first what""".split())


@dataclass
class Request:
    minutes: int | None = None
    time_note: str | None = None
    depth: str | None = None          # "short" | "detailed" | None
    easy: bool = False
    stressed: bool = False
    want: set[str] = field(default_factory=set)
    avoid: set[str] = field(default_factory=set)
    only_parts: set[str] = field(default_factory=set)
    modules: set[int] = field(default_factory=set)
    skip_modules: set[int] = field(default_factory=set)
    only_topics: list[str] = field(default_factory=list)
    focus_topics: list[str] = field(default_factory=list)


def _number(text: str) -> float:
    return float(_NUMBER_WORDS.get(text, 0) or text)


def _read_time(text: str) -> tuple[int | None, str | None]:
    hours = 0.0
    if re.search(r"\b(?:an|one|1) hour and (?:a )?half\b", text):
        return 90, None
    if match := re.search(rf"\b({_NUM}) and (?:a )?half hours?\b", text):
        return round((_number(match[1]) + 0.5) * 60), None
    if re.search(r"\bhalf an? hour\b", text):
        return 30, None
    if match := re.search(rf"\b({_NUM})\s*(?:hours?|hrs?|h)\b", text):
        hours = _number(match[1])
    elif re.search(r"\ban hour\b", text):
        hours = 1.0
    minutes = 0.0
    if match := re.search(rf"\b({_NUM})\s*(?:minutes?|mins?)\b", text):
        minutes = _number(match[1])
    days = None
    if match := re.search(rf"\b({_NUM})\s*days?\b", text):
        days = _number(match[1])
    elif re.search(r"\b(?:a|per) week\b|\bone week\b|\bnext week\b", text):
        days = 7.0
    total = hours * 60 + minutes
    if total and days and re.search(r"\b(?:a|per|each|every)\s*day\b|\bdaily\b", text):
        return round(total * days), f"{days:g} days at {total / 60:g} hours a day"
    if total:
        return round(total), None
    if days:
        return round(days * _HOURS_A_DAY * 60), (
            f"{days:g} days, counted as {_HOURS_A_DAY} hours of study a day")
    if re.search(r"\btonight\b|\btomorrow\b", text):
        return _HOURS_A_DAY * 60, f"one evening, counted as {_HOURS_A_DAY} hours"
    return None, None


def _read_modules(text: str) -> tuple[set[int], set[int]]:
    chosen: set[int] = set()
    skipped: set[int] = set()
    item = r"(?:\d{1,2}|" + "|".join(_NUMBER_WORDS) + r")"
    # "minutes" and friends after a number mean it was never a module number.
    pattern = re.compile(
        rf"\b(?:modules?|units?|chapters?)\s+({item}(?:\s*(?:,|and|&|to|-|–|,\s*and)\s*"
        rf"{item}(?!\s*(?:hours?|hrs?|h|minutes?|mins?|days?)\b))*)")
    for match in pattern.finditer(text):
        tokens = re.findall(rf"{item}|to|-|–", match[1])
        numbers: set[int] = set()
        previous, ranged = None, False
        for token in tokens:
            if token in ("to", "-", "–"):
                ranged = True
                continue
            value = int(_number(token))
            if ranged and previous is not None and previous < value <= previous + 20:
                numbers.update(range(previous, value + 1))
            numbers.add(value)
            previous, ranged = value, False
        before = re.split(r"[.;,]|\bbut\b", text[:match.start()])[-1]
        left_out = re.search(rf"\b(?:{_NEGATION}|{_KNOWN})\b", before)
        (skipped if left_out else chosen).update(numbers)
    return chosen - skipped, skipped


def _topic(phrase: str) -> str:
    words = [w for w in re.findall(r"[a-z0-9][a-z0-9'+-]*", phrase)
             if w not in _STOP and w not in _NUMBER_WORDS and not w.isdigit()]
    return " ".join(words)


def parse_request(text: str) -> Request:
    """What the student asked for, read with rules and nothing guessed."""
    text = " ".join(str(text or "").replace("’", "'").lower().split())
    request = Request()
    minutes, request.time_note = _read_time(text)
    if minutes is not None:
        request.minutes = max(MIN_MINUTES, min(MAX_MINUTES, minutes))
    request.modules, request.skip_modules = _read_modules(text)

    for part, words in _PARTS.items():
        if not re.search(rf"\b(?:{words})\b", text):
            continue
        if re.search(rf"\b{_NEGATION}\s+(?:the\s+|any\s+|more\s+)?(?:{words})\b", text):
            request.avoid.add(part)
        elif re.search(rf"\b(?:only|just)\s+(?:the\s+)?(?:\w+\s+)?(?:{words})\b|"
                       rf"\b(?:{words})\s+only\b", text):
            request.only_parts.add(part)
        else:
            request.want.add(part)
    if request.only_parts:
        # "only formulas and definitions": the second half of the list counts too.
        request.only_parts |= request.want
        request.want = set(request.only_parts)

    request.easy = bool(re.search(r"\b(?:easy|easier|simple|simpler|basic)\b", text))
    request.stressed = bool(re.search(
        r"\b(?:important|key|main|must[- ]know|essentials?|high[- ]yield|stressed|crucial)\b", text))
    if re.search(r"\b(?:short|brief|briefly|quick|quickly|crash|summary|summar\w+|fast|concise)\b", text):
        request.depth = "short"
    elif re.search(r"\b(?:in detail|detailed|in depth|in-depth|thorough\w*|deeply|from scratch)\b", text):
        request.depth = "detailed"

    for match in re.finditer(r"\b(only|just|focus(?:ing)? on|mainly|mostly|weak (?:in|at|on)|"
                             r"struggl\w+ with)\s+([^.;,]+?)(?=\s+(?:in|within|with|and skip|but)\b|[.;,]|$)",
                             text):
        topic = _topic(match[2])
        if topic:
            target = request.only_topics if match[1] in ("only", "just") else request.focus_topics
            target.append(topic)
    return request


# --- The material ----------------------------------------------------------------------

_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'$(])")


def _words(text: str) -> set[str]:
    return {w.rstrip("s") for w in re.findall(r"[a-z][a-z0-9-]{2,}", str(text or "").lower())
            if w not in _STOP}


def _strings(value) -> list[str]:
    return [str(item).strip() for item in (value or []) if str(item or "").strip()]


def key_idea(section: dict, sentences: int = 2) -> str:
    """The sentences that say what the section is about, in their original order.

    The first sentence is often housekeeping ("before we start, note that..."), so
    sentences are ranked by how much they talk about the heading and the terms the
    section defines. They are quoted whole; nothing is rewritten.
    """
    text = str(section.get("explanation") or "").strip()
    parts = [p.strip() for p in _SENTENCE.split(text.replace("\n", " ")) if p.strip()]
    if len(parts) <= sentences:
        return " ".join(parts)
    about = _words(section.get("heading"))
    for item in section.get("definitions") or []:
        if isinstance(item, dict):
            about |= _words(item.get("term"))
    ranked = sorted(range(len(parts)),
                    key=lambda i: (-len(about & _words(parts[i])), i))[:sentences]
    return " ".join(parts[i] for i in sorted(ranked))


def _section(lecture: dict, index: int, raw: dict) -> dict:
    examples = [
        {"title": str(e.get("description") or "").strip(),
         "text": str(e.get("illustration") or "").strip()}
        for e in raw.get("examples") or [] if isinstance(e, dict) and e.get("illustration")
    ]
    # Shortest first: "easy" cannot be judged by a rule, but short is a fair stand-in
    # and it is what the page says it did.
    examples.sort(key=lambda e: len(e["text"]))
    diagram = raw.get("diagram") if isinstance(raw.get("diagram"), dict) else {}
    return {
        "lecture_id": str(lecture["lecture_id"]), "note_id": str(lecture["note_id"]),
        "lecture": lecture["title"], "index": index,
        "heading": str(raw.get("heading") or "").strip() or lecture["title"],
        "idea": key_idea(raw), "line": key_idea(raw, 1),
        "explanation": str(raw.get("explanation") or "").strip(),
        "stressed": _strings(raw.get("instructor_emphasis")),
        "formulas": _strings(raw.get("formulas")),
        "definitions": [
            {"term": str(d.get("term")).strip(), "definition": str(d.get("definition") or "").strip()}
            for d in raw.get("definitions") or [] if isinstance(d, dict) and d.get("term")],
        "examples": examples,
        "mistakes": _strings(raw.get("common_misconceptions")),
        "diagram": diagram.get("mermaid_code") or None,
        "pictures": [p for p in raw.get("pictures") or [] if isinstance(p, dict)],
    }


def lecture_material(lecture: dict) -> dict:
    """One approved note, as the sections and questions exam prep chooses from."""
    content = lecture.get("content") if isinstance(lecture.get("content"), dict) else {}
    return {
        **{k: lecture[k] for k in ("lecture_id", "note_id", "title")},
        "summary": str(content.get("summary") or "").strip(),
        "recap": str(content.get("revision_summary") or "").strip(),
        "sections": [_section(lecture, i, raw)
                     for i, raw in enumerate(content.get("sections") or [])
                     if isinstance(raw, dict)],
        "questions": [
            {"question": str(q.get("question")).strip(), "answer": str(q.get("answer") or "").strip()}
            for q in content.get("questions_and_answers") or []
            if isinstance(q, dict) and q.get("question")],
    }


def course_material(db: Session, course_id: UUID, user: User) -> tuple[list[dict], list[str]]:
    """The course as modules holding their lectures, and the modules with nothing yet.

    A lecture is placed once, under the first module it taught something in, so a
    student with five hours does not read it twice. Where no lecture has been matched
    to the syllabus, each lecture stands as its own part: the student still gets the
    course in teaching order instead of an empty page.
    """
    from app.services.course_lecture_service import _course_notes
    from app.services.course_modules import course_modules

    lectures = {}
    for item in _course_notes(db, course_id, user):
        note = item["note"]
        lectures[str(item["lecture"].id)] = lecture_material({
            "lecture_id": item["lecture"].id, "note_id": note.id,
            "title": item["title"], "content": note.content})
    modules, empty, placed = [], [], set()
    for position, unit in enumerate(
            course_modules(db, course_id, user).get("modules") or [], start=1):
        ids = [str(c["lecture_id"]) for c in unit["classes"]
               if str(c["lecture_id"]) in lectures and str(c["lecture_id"]) not in placed]
        number = unit.get("unit_number") or position
        if not ids:
            empty.append({"number": number, "title": unit["title"]})
            continue
        placed.update(ids)
        modules.append({"id": str(unit["id"] or f"part-{number}"), "number": number,
                        "title": unit["title"], "lectures": [lectures[i] for i in ids]})
    rest = [lecture for key, lecture in lectures.items() if key not in placed]
    if modules and rest:
        modules.append({"id": "other", "number": None,
                        "title": "Lectures not matched to a module", "lectures": rest})
    elif rest:
        modules = [{"id": f"lecture-{n}", "number": n, "title": lecture["title"],
                    "lectures": [lecture]} for n, lecture in enumerate(rest, start=1)]
        # These numbers count lectures, not syllabus modules.
        for module in modules:
            module["is_lecture"] = True
    return modules, empty


# --- Spending the time -----------------------------------------------------------------

# Studying, not skimming: slower than the 160 words a minute used for reading estimates.
STUDY_WPM = 90
MINUTES_PER_FORMULA = 1.0
MINUTES_PER_QUESTION = 1.5
# One line, then the formulas, then key terms and mistakes, then an example, then the
# full explanation. One line on every topic beats four topics missing.
GLANCE, CORE, TERMS, WORKED, FULL = range(5)
_LEVEL_NAME = {GLANCE: "one line", CORE: "core", TERMS: "essentials", WORKED: "with examples", FULL: "full notes"}


def _count(text: str) -> int:
    return len(str(text or "").split())


def render(section: dict, level: int, request: Request) -> dict:
    """One section at one level of detail, honouring what was asked for and refused."""
    only = request.only_parts

    def show(part: str, from_level: int) -> bool:
        if part in request.avoid:
            return False
        if only:
            return part in only
        return level >= from_level or part in request.want

    examples = section["examples"] if show("examples", WORKED) else []
    if level < FULL:
        examples = examples[:1]
    out = {
        **{k: section[k] for k in ("lecture_id", "note_id", "lecture", "index", "heading")},
        "level": _LEVEL_NAME[level],
        "idea": "" if only or level == FULL else (
            section["line"] if level == GLANCE else section["idea"]),
        "explanation": section["explanation"] if level == FULL and not only else "",
        "stressed": [] if only else section["stressed"][:1 if level == GLANCE else None],
        "formulas": section["formulas"] if show("formulas", CORE) else [],
        "definitions": section["definitions"] if show("definitions", TERMS) else [],
        "examples": examples,
        "mistakes": section["mistakes"] if show("mistakes", TERMS) else [],
        "diagram": section["diagram"] if level >= WORKED and not only else None,
        "pictures": section["pictures"] if level >= TERMS and not only else [],
    }
    words = (_count(out["idea"]) + _count(out["explanation"])
             + sum(_count(t) for t in out["stressed"] + out["mistakes"])
             + sum(_count(d["term"]) + _count(d["definition"]) for d in out["definitions"])
             + sum(_count(e["title"]) + _count(e["text"]) for e in out["examples"]))
    out["minutes"] = round(words / STUDY_WPM + len(out["formulas"]) * MINUTES_PER_FORMULA, 2)
    return out


def _matches(topic: str, module: dict, lecture: dict, section: dict) -> bool:
    wanted = _words(topic) or {topic}
    close = _words(section["heading"])
    for item in section["definitions"]:
        close |= _words(item["term"])
    return wanted <= close or wanted <= _words(module["title"]) or wanted <= _words(lecture["title"])


def _plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def shown_time(minutes: float) -> str:
    total = max(1, round(minutes))
    hours, rest = divmod(total, 60)
    if not hours:
        return _plural(rest, "minute")
    return _plural(hours, "hour") + (f" {_plural(rest, 'minute')}" if rest else "")


def build_pack(modules: list[dict], empty: list[dict], request: Request) -> dict:
    """The course cut to the request. Pure: same notes and words, same document."""
    understood, problems = [], []
    # Nothing matched to the syllabus yet: a number can only mean a lecture.
    by_lecture = bool(modules) and all(m.get("is_lecture") for m in modules)
    if by_lecture and (request.modules or request.skip_modules):
        problems.append("These classes are not matched to syllabus modules yet, so the "
                        "numbers you gave were read as lecture numbers.")
    without_notes = {m["number"]: m["title"] for m in empty}

    chosen = modules
    if request.modules:
        chosen = [m for m in modules if m["number"] in request.modules]
        for number in sorted(request.modules):
            if number in without_notes and not by_lecture:
                problems.append(f"Module {number} ({without_notes[number]}) has no published "
                                "notes yet, so there is nothing to revise from.")
            elif number not in {m["number"] for m in modules}:
                problems.append(f"There is no {'lecture' if by_lecture else 'module'} "
                                f"{number} with notes in this course.")
    if request.skip_modules:
        chosen = [m for m in chosen if m["number"] not in request.skip_modules]

    entries = [(module, lecture, section) for module in chosen
               for lecture in module["lectures"] for section in lecture["sections"]]
    if request.only_topics:
        found = [topic for topic in request.only_topics
                 if any(_matches(topic, *entry) for entry in entries)]
        for topic in request.only_topics:
            if topic not in found:
                problems.append(f"“{topic}” was not found in your teacher's notes, "
                                "so it did not narrow anything.")
        if found:
            entries = [e for e in entries if any(_matches(t, *e) for t in found)]
            understood.append("Only " + ", ".join(found))
    focused = set()
    for topic in request.focus_topics:
        hits = [i for i, e in enumerate(entries) if _matches(topic, *e)]
        if hits:
            focused.update(hits)
            understood.append(f"More time on {topic}")
        else:
            problems.append(f"“{topic}” was not found in your teacher's notes.")

    if request.minutes:
        understood.insert(0, request.time_note or shown_time(request.minutes))
    picked = sorted(request.modules & ({m["number"] for m in chosen}))
    word = "Lecture" if by_lecture else "Module"
    if picked:
        understood.append(f"{word} " + ", ".join(map(str, picked)))
    if request.skip_modules:
        understood.append(f"Leave out {word.lower()} "
                          + ", ".join(map(str, sorted(request.skip_modules))))
    if request.only_parts:
        understood.append("Only " + ", ".join(_LABELS[p] for p in sorted(request.only_parts)))
    else:
        if request.stressed:
            understood.append("What your teacher stressed first")
        if "examples" in request.want:
            understood.append("The shortest example for each idea" if request.easy
                              else "Examples included")
        elif request.easy:
            understood.append("Short explanations before long ones")
        for part in sorted(request.want - {"examples"}):
            understood.append(f"{_LABELS[part].capitalize()} included")
    for part in sorted(request.avoid):
        understood.append(f"No {_LABELS[part]}")
    if request.depth:
        understood.append("Short version" if request.depth == "short" else "Full detail")

    # A fifth of the time is for answering questions and a tenth for stopping: reading
    # for five hours straight is not five hours of revision.
    budget = request.minutes * 0.7 if request.minutes else None
    ceiling = WORKED if request.depth == "short" or request.easy else FULL
    start = GLANCE if request.minutes else (
        {"short": TERMS, "detailed": FULL}.get(request.depth or "", WORKED))
    levels = [start] * len(entries)
    versions = [{level: render(e[2], level, request) for level in range(5)} for e in entries]

    def spent() -> float:
        return sum(versions[i][levels[i]]["minutes"] for i in range(len(entries)) if i not in dropped)

    # What the teacher stressed comes first; then teaching order.
    priority = sorted(range(len(entries)), key=lambda i: (
        i not in focused, -len(entries[i][2]["stressed"]), i))
    dropped: set[int] = set()
    if budget is not None:
        for index in reversed(priority):
            if spent() <= budget or len(dropped) >= len(entries) - 1:
                break
            dropped.add(index)
        remaining = budget - spent()
        for level in range(CORE, ceiling + 1):
            for index in priority:
                if index in dropped:
                    continue
                extra = versions[index][level]["minutes"] - versions[index][levels[index]]["minutes"]
                if levels[index] == level - 1 and extra <= remaining:
                    levels[index] = level
                    remaining -= extra

    question_room = int(request.minutes * 0.2 / MINUTES_PER_QUESTION) if request.minutes else None
    out, schedule = [], []
    clock = since_break = 0.0

    def step(kind: str, title: str, minutes: float, module_id: str | None = None) -> None:
        nonlocal clock
        minutes = max(1, round(minutes))
        schedule.append({"kind": kind, "title": title, "minutes": minutes,
                         "starts_at": round(clock), "module_id": module_id})
        clock += minutes

    for module in chosen:
        mine = [i for i, e in enumerate(entries) if e[0] is module]
        sections = [versions[i][levels[i]] for i in mine if i not in dropped]
        # "Only formulas" leaves sections that have none; an empty heading helps no one.
        sections = [s for s in sections if any(
            s[k] for k in ("idea", "explanation", "stressed", "formulas", "definitions",
                           "examples", "mistakes"))]
        left = [entries[i][2]["heading"] for i in mine if i in dropped]
        if not sections and not left:
            continue
        questions = [] if "questions" in request.avoid or (
            request.only_parts and "questions" not in request.only_parts) else [
            {**q, "lecture": lecture["title"]} for lecture in module["lectures"]
            for q in lecture["questions"]
            if any(entries[i][1] is lecture for i in mine)]
        if question_room is not None and questions:
            # Shared out between the modules still to come, so the first does not take all.
            share = -(-question_room // max(1, len(chosen) - len(out)))
            questions = questions[:share]
            question_room -= len(questions)
        minutes = sum(s["minutes"] for s in sections)
        if request.minutes and since_break >= 45:
            step("break", "Break", 10)
            since_break = 0.0
        if sections:
            step("study", module["title"], minutes, module["id"])
        if questions:
            step("recall", "Answer without looking", len(questions) * MINUTES_PER_QUESTION,
                 module["id"])
        since_break += minutes + len(questions) * MINUTES_PER_QUESTION
        out.append({
            "id": module["id"], "title": module["title"], "number": module["number"],
            "is_lecture": bool(module.get("is_lecture")),
            "lectures": [{"lecture_id": str(l["lecture_id"]), "note_id": str(l["note_id"]),
                          "title": l["title"]} for l in module["lectures"]],
            "minutes": max(1, round(minutes)) if sections else 0, "sections": sections,
            "questions": questions, "left_out": left,
        })

    stressed = sum(len(s["stressed"]) for m in out for s in m["sections"])
    formulas = sum(len(s["formulas"]) for m in out for s in m["sections"])
    spare = 0
    if request.minutes and out:
        last = min(20, request.minutes * 0.1, stressed * 0.4 + formulas * 0.5,
                   request.minutes - clock)
        if last >= 2:
            step("recall", "Last look at stressed points and formulas", last)
        spare = max(0, round(request.minutes - clock))
        if spare >= 15:
            step("practice", "Practice questions and past papers", spare)
    return {
        "understood": understood,
        "problems": problems,
        "minutes_available": request.minutes,
        "minutes_planned": round(clock) if schedule else 0,
        "practice_minutes": spare if spare >= 15 else 0,
        "modules": out,
        "schedule": schedule,
        "left_out": sum(len(m["left_out"]) for m in out),
        "without_notes": [m for m in empty if not request.modules or m["number"] in request.modules],
        "counts": {
            "sections": sum(len(m["sections"]) for m in out), "stressed": stressed,
            "formulas": formulas,
            "examples": sum(len(s["examples"]) for m in out for s in m["sections"]),
            "questions": sum(len(m["questions"]) for m in out),
        },
    }


def exam_pack(db: Session, course_id: UUID, user: User, text: str) -> dict:
    modules, empty = course_material(db, course_id, user)
    return build_pack(modules, empty, parse_request(text))
