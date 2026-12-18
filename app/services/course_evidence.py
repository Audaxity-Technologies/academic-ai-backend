"""What the whole-course tutor reads when a question is bigger than one passage.

Similarity search answers "what is a rolling hash?" well. It cannot answer "teach me
module 3", "what did my teacher stress?" or "give me the semester in short": no single
passage resembles those questions, so the four nearest ones are four accidents.

Those questions have an answer in the structure of the notes instead: the modules, the
lectures in each, what was stressed, which examples were used. This module recognises
them with rules and lays that structure out as numbered passages the tutor can cite like
any other. No model call and no search; everything else still goes to search.
"""
from __future__ import annotations

import re
from uuid import NAMESPACE_URL, uuid5

from app.services.exam_prep_service import _read_modules, _words

_WHOLE = re.compile(
    r"\b(?:(?:whole|entire|full|complete|all (?:of )?the)\s+(?:syllabus|semester|course|subject|term|notes)"
    r"|(?:syllabus|semester|course|subject)\s+(?:in short|overview|summary|so far)"
    r"|(?:summar\w+|overview|recap|outline)\s+(?:of\s+)?(?:the\s+|this\s+|my\s+)?"
    r"(?:syllabus|semester|course|subject|term|everything)"
    r"|where (?:do|should) i (?:start|begin)|what (?:have we|did we|has been) (?:cover\w*|taught|done))\b", re.I)
_STRESSED = re.compile(
    r"\b(?:(?:teacher|professor|sir|ma'?am|instructor|faculty)\b.*\b(?:stress\w*|emphasi\w+|important|focus\w*|repeat\w*)"
    r"|(?:most\s+)?important\s+(?:topics?|points?|things?|questions?|concepts?)"
    r"|what (?:is|are|was|were) (?:the )?(?:most )?important)\b", re.I)
_EXAMPLES = re.compile(
    r"\b(?:what|which|all|list|show)\b.*\bexamples?\b.*\b(?:teacher|professor|sir|ma'?am|class|lectures?|semester|course)\b", re.I)
# The whole message, not just its first word: "ok so why does greedy fail?" is a new question.
_CONTINUE = re.compile(
    r"^\W*(?:(?:ok(?:ay)?|yes|sure|please|now|then|and)\W+)*"
    r"(?:next|continue|go on|carry on|keep going|more|yes|ok(?:ay)?|sure|start|move on|"
    r"quiz me|test me|(?:give me )?another example)"
    r"(?:\s+(?:part|topic|section|one|please|with|to|the|next|on|this|that|it))*\W*$", re.I)
_TEACH = re.compile(r"\b(?:teach|explain|revise|cover|summar\w+|recap|quiz|test|start|overview)\b", re.I)

PASSAGE_CHARS = 1100
MAX_PASSAGES = 10


def _passage_id(note_id: str, index: int | None = None) -> str:
    """Citations are stored and returned with a UUID. These passages come from the note
    rather than the search index, so they get a stable one of their own."""
    return str(uuid5(NAMESPACE_URL, f"note:{note_id}:{index}"))


def _cut(text: str, limit: int) -> str:
    text = " ".join(str(text or "").split())
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0] + "…"


def module_asked_about(question: str, modules: list[dict]) -> dict | None:
    """The module a question names, by number or by its title. None if it names none."""
    chosen, _ = _read_modules(" ".join(question.lower().split()))
    for module in modules:
        if module["number"] in chosen and not module.get("is_lecture"):
            return module
    asked = _words(question)
    best, score = None, 0.0
    if not _TEACH.search(question):
        return None
    for module in modules:
        title = _words(module["title"])
        if len(title) < 2:
            continue
        share = len(title & asked) / len(title)
        # Every significant word of a short title, or most of a long one.
        if share > score and (share >= 0.99 or (len(title & asked) >= 3 and share >= 0.6)):
            best, score = module, share
    return best


def _section_passage(module: dict, lecture: dict, section: dict, limit: int = PASSAGE_CHARS) -> dict:
    lines = []
    if section["stressed"]:
        lines.append("Teacher stressed: " + " | ".join(section["stressed"]))
    if section["examples"]:
        lines.append("Teacher's example: " + " | ".join(
            f"{e['title']}: {_cut(e['text'], 260)}" for e in section["examples"][:2]))
    if section["formulas"]:
        lines.append("Formulas: " + " ; ".join(section["formulas"][:5]))
    used = sum(len(line) for line in lines)
    lines.insert(0, "Idea: " + _cut(section["explanation"] or section["idea"], max(300, limit - used)))
    return {
        "source": {
            "chunk_id": _passage_id(section["note_id"], section["index"]),
            "title": section["heading"], "source_type": "note_section",
            "lecture_id": section["lecture_id"], "score": 1.0,
            "section": section["heading"], "lecture_title": lecture["title"],
        },
        "text": f"{module['title']} / {lecture['title']} / {section['heading']}\n" + "\n".join(lines),
    }


def _lecture_passage(module: dict, lecture: dict) -> dict:
    stressed = [point for s in lecture["sections"] for point in s["stressed"]]
    examples = [e["title"] for s in lecture["sections"] for e in s["examples"] if e["title"]]
    lines = ["Summary: " + _cut(lecture["recap"] or lecture["summary"], 420),
             "Sections: " + "; ".join(s["heading"] for s in lecture["sections"])]
    if stressed:
        lines.append("Teacher stressed: " + _cut(" | ".join(stressed), 420))
    if examples:
        lines.append("Examples the teacher gave: " + _cut("; ".join(examples), 220))
    return {
        "source": {
            "chunk_id": _passage_id(lecture["note_id"]), "title": lecture["title"],
            "source_type": "note_section", "lecture_id": str(lecture["lecture_id"]),
            "score": 1.0, "section": None, "lecture_title": lecture["title"],
        },
        "text": f"{module['title']} / {lecture['title']}\n" + "\n".join(lines),
    }


def structured_evidence(question: str, earlier: list[str], modules: list[dict]) -> list[dict] | None:
    """Passages for a question about the course's shape, or None to search instead.

    `earlier` is the student's previous messages, newest last. They matter only when the
    new one is a bare "next" or "quiz me", which continues whatever was being taught.
    """
    if not modules:
        return None
    asked = question
    if len(question.split()) <= 8 and _CONTINUE.search(question):
        for previous in reversed(earlier):
            if module_asked_about(previous, modules) or _WHOLE.search(previous):
                asked = previous
                break
    module = module_asked_about(asked, modules)
    if module is not None:
        passages = [_section_passage(module, lecture, section)
                    for lecture in module["lectures"] for section in lecture["sections"]]
        return passages[:MAX_PASSAGES] or None

    stressed, examples = _STRESSED.search(asked), _EXAMPLES.search(asked)
    if stressed or examples:
        # A question that also names a subject ("important points about KMP") is a search.
        topic = _words(asked) - {"teacher", "professor", "sir", "instructor", "faculty", "stres",
                                 "stressed", "emphasise", "emphasised", "emphasize", "emphasized",
                                 "point", "concept", "what", "which", "did", "were", "was", "clas",
                                 "list", "all", "during", "term", "most", "does", "has", "said",
                                 "give", "gave", "given", "used", "use", "our", "main", "key"}
        if topic and any(topic & _words(s["heading"]) for m in modules
                         for lecture in m["lectures"] for s in lecture["sections"]):
            return None
        keep = "stressed" if stressed else "examples"
        passages = [_section_passage(m, lecture, s, 420) for m in modules
                    for lecture in m["lectures"] for s in lecture["sections"] if s[keep]]
        return passages[:MAX_PASSAGES * 2] or None
    if _WHOLE.search(asked):
        return [_lecture_passage(m, lecture) for m in modules
                for lecture in m["lectures"]][:MAX_PASSAGES + 2] or None
    return None


def course_map(modules: list[dict], empty: list[dict], limit: int = 1500) -> str:
    """The course on a few lines, so the tutor always knows where a question sits."""
    lines = []
    for module in modules:
        name = (f"Module {module['number']}: {module['title']}"
                if module["number"] and not module.get("is_lecture") else module["title"])
        lines.append(f"- {name} ({'; '.join(l['title'] for l in module['lectures'])})")
    if empty:
        lines.append("- Not taught yet: " + "; ".join(f"Module {m['number']}: {m['title']}" for m in empty))
    return _cut_lines(lines, limit)


def _cut_lines(lines: list[str], limit: int) -> str:
    out, used = [], 0
    for line in lines:
        if used + len(line) > limit:
            out.append("- (more lectures not listed)")
            break
        out.append(line)
        used += len(line) + 1
    return "\n".join(out)


__all__ = ["course_map", "module_asked_about", "structured_evidence"]
