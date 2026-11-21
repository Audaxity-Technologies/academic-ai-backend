"""One document for a whole course, for the night before the examination.

Every other view here is per lecture, which is right while a course is being taught and
wrong when it is being revised. A student with four lectures behind them and one evening
left does not want four documents; they want the formulas on one page, the mistakes that
cost marks on another, and the ability to see the unit as a single shape.

Two decisions define this module.

**No model call.** This is assembled from stored, teacher-approved notes by rearranging
them. That makes it instant, free, repeatable, and incapable of inventing a formula on the
evening before a paper — which is exactly when a plausible-looking invention would do the
most damage. Nothing here is generated; everything is quoted, and every item says which
lecture it came from.

**Nothing is ranked by importance.** The temptation is to mark some formulas "high yield".
That would be a claim about an examination nobody here has seen. What this does instead is
report what the teacher stressed, separately from the rest, because "the teacher said this
is where marks are lost" is a fact about the notes rather than a prediction.

Deduplication is by meaning rather than by string, so the same formula taught twice
appears once and cites both lectures.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

# --- Normalising, so the same thing taught twice is recognised as one ------------------

_TYPOGRAPHY = str.maketrans({
    "‘": "'", "’": "'", "“": '"', "”": '"',
    "–": "-", "—": "-", "−": "-", " ": " ",
})

# LaTeX wrappers that change how a formula is drawn but not what it says. Stripped only
# for the comparison; the formula is always *shown* exactly as the teacher wrote it.
_LATEX_NOISE = re.compile(
    r"\\(?:left|right|displaystyle|text|mathrm|tfrac|dfrac|frac|cdot|,|;|!|quad|qquad)"
)


def _plain(text: str) -> str:
    """A form for comparing two pieces of prose."""
    return " ".join(str(text or "").translate(_TYPOGRAPHY).split()).casefold()


def formula_key(formula: str) -> str:
    """A form for deciding whether two formulas are the same formula.

    `I = \\tfrac{1}{2}MR^2` and `I = \\frac{1}{2} M R^2` are one result written two
    ways. Spacing, braces and the interchangeable fraction macros are dropped for the
    comparison so the formula sheet does not list it twice.
    """
    bare = _LATEX_NOISE.sub("", str(formula or ""))
    bare = re.sub(r"[{}\\$\s]", "", bare)
    return bare.translate(_TYPOGRAPHY).casefold()


# --- What a consolidated document is made of ------------------------------------------

@dataclass
class Sourced:
    """One item, and every lecture it was taught in.

    `sources` is a list because a formula introduced in lecture one and used again in
    lecture four belongs to both, and a student revising wants to know that: an item
    taught repeatedly is usually one the teacher thinks matters.
    """

    text: str
    detail: str | None = None
    sources: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"text": self.text, "detail": self.detail,
                "sources": self.sources, "repeated": len(self.sources) > 1}


class _Collector:
    """Gathers items across lectures, keeping the first wording and all sources."""

    def __init__(self, key=_plain) -> None:
        self._items: dict[str, Sourced] = {}
        self._key = key

    def add(self, text: str, source: str, detail: str | None = None) -> None:
        text = str(text or "").strip()
        if not text:
            return
        key = self._key(text)
        if not key:
            return
        found = self._items.get(key)
        if found is None:
            # First wording wins, so the student reads the teacher's words, not a
            # normalised version of them.
            self._items[key] = Sourced(text=text, detail=detail, sources=[source])
            return
        if source not in found.sources:
            found.sources.append(source)
        if found.detail is None and detail:
            found.detail = detail

    def items(self) -> list[Sourced]:
        return list(self._items.values())


# --- Building the document -------------------------------------------------------------

def _sections(content: dict) -> list[dict]:
    raw = content.get("sections")
    return [item for item in (raw or []) if isinstance(item, dict)]


def build_revision(notes: list[tuple[str, dict]]) -> dict[str, Any]:
    """Consolidate approved notes into one revision document.

    `notes` is `(lecture_title, note_content)` in teaching order — the order the
    course was taught, not the order the rows came back, because a unit only makes
    sense read forwards.

    Returns plain data. Nothing is inferred about the student: this describes the
    material, and a student who has answered no questions still gets the full
    document rather than an empty page.
    """
    formulas = _Collector(key=formula_key)
    definitions = _Collector()
    emphasis = _Collector()
    misconceptions = _Collector()
    objectives = _Collector()

    outline: list[dict] = []
    for title, content in notes:
        content = content if isinstance(content, dict) else {}
        for objective in content.get("learning_objectives") or []:
            objectives.add(objective, title)

        headings: list[str] = []
        for section in _sections(content):
            heading = str(section.get("heading") or "").strip()
            if heading:
                headings.append(heading)
            where = f"{title} — {heading}" if heading else title
            for formula in section.get("formulas") or []:
                formulas.add(formula, where)
            for item in section.get("definitions") or []:
                if isinstance(item, dict) and item.get("term"):
                    definitions.add(str(item["term"]), where,
                                    detail=str(item.get("definition") or "") or None)
            for point in section.get("instructor_emphasis") or []:
                emphasis.add(point, where)
            for point in section.get("common_misconceptions") or []:
                misconceptions.add(point, where)

        outline.append({
            "lecture": title,
            "summary": str(content.get("summary") or "").strip() or None,
            # The teacher's own closing summary where there is one: the shortest
            # honest description of a lecture is usually the one they wrote.
            "revision_summary": str(content.get("revision_summary") or "").strip() or None,
            "headings": headings,
            "questions": [
                {"question": str(qa.get("question") or ""),
                 "answer": str(qa.get("answer") or "")}
                for qa in (content.get("questions_and_answers") or [])
                if isinstance(qa, dict) and qa.get("question")
            ],
        })

    document = {
        "lectures": len(notes),
        "outline": outline,
        "formula_sheet": [item.as_dict() for item in formulas.items()],
        "definitions": [item.as_dict() for item in definitions.items()],
        # Named for what they are rather than as "important": the teacher said these,
        # and that is a fact about the notes, not a prediction about the paper.
        "stressed_by_teacher": [item.as_dict() for item in emphasis.items()],
        "common_mistakes": [item.as_dict() for item in misconceptions.items()],
        "objectives": [item.as_dict() for item in objectives.items()],
    }
    document["counts"] = {
        "formulas": len(document["formula_sheet"]),
        "definitions": len(document["definitions"]),
        "stressed": len(document["stressed_by_teacher"]),
        "mistakes": len(document["common_mistakes"]),
        "questions": sum(len(item["questions"]) for item in outline),
    }
    # An honest estimate of reading time, from the words actually in the document,
    # at a deliberately unhurried 160 wpm. A student deciding whether this fits
    # before bed is better served by a slight overestimate.
    words = sum(
        len(str(value).split())
        for group in ("definitions", "stressed_by_teacher", "common_mistakes")
        for item in document[group]
        for value in (item["text"], item["detail"] or "")
    ) + sum(
        len(str(item.get("summary") or "").split())
        + len(str(item.get("revision_summary") or "").split())
        + sum(len(q["question"].split()) + len(q["answer"].split())
              for q in item["questions"])
        for item in outline
    )
    document["reading_minutes"] = max(1, round(words / 160))
    return document
