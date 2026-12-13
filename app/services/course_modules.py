"""A course seen as its modules, and as its days.

Everything else here is organised by lecture, which is how a course is *taught*
and not how it is *revised*. A student opening a subject a week before an
examination thinks in modules — "I have done rotational motion, I have not done
thermodynamics" — and a student who missed Tuesday thinks in days. Neither of
them thinks in lecture rows ordered by upload time.

The syllabus already says what the modules are: a confirmed syllabus document
has units, units have topics, and `syllabus_coverage_service` already decides
which topics a lecture covered. This module does no new analysis. It takes that
coverage and answers two questions it was not shaped to answer:

* **For the student** — which classes belong to which module, and what has been
  taught in each so far.
* **For the teacher** — what was left behind. Not "this topic is uncovered",
  which is true of everything not yet reached, but the narrower and more useful
  **a topic in a module you have already moved past**. A teacher who skipped one
  thing in module two and is now teaching module three has lost it: nothing in
  the product tells them, and the students find out in the examination.

That distinction is the whole point of this file, and it is why "left behind"
is computed from the *order* of the units rather than from coverage alone.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.constants import NoteStatus, UserRole
from app.models.lecture import Lecture
from app.models.note import Note
from app.models.syllabus_unit import SyllabusUnit
from app.models.user import User
from app.services.syllabus_coverage_service import checked_version, course_progress

# A topic the teacher has demonstrably reached. Anything weaker is "not taught"
# for the purpose of saying what was left behind: a topic that was mentioned in
# passing is exactly the kind a teacher thinks they covered and a student does
# not know.
TAUGHT = {"covered", "partially_covered"}


def course_modules(db: Session, course_id: UUID, user: User,
                   version: UUID | None = None, legacy: bool = False) -> dict:
    """The course as modules and as days, with what has been left behind.

    Returns the same shape whoever asks; what differs is the material it is
    computed from, because `course_progress` already restricts a student to
    lectures whose notes are approved.
    """
    version = checked_version(db, course_id, version, legacy)
    progress = course_progress(db, course_id, version, user)
    classes = _classes(db, course_id, user)

    units = _ordered_units(db, progress["units"], version)
    _attach_classes(units, progress, classes)
    _mark_left_behind(units)

    return {
        "syllabus_document_id": version,
        "modules": units,
        "days": _days(classes),
        # The headline a teacher needs on a dashboard: how much was skipped and
        # is now behind them.
        "left_behind": sum(len(unit["left_behind"]) for unit in units),
        "modules_moved_past_with_gaps": [
            {"id": unit["id"], "title": unit["title"], "left": len(unit["left_behind"])}
            for unit in units if unit["left_behind"]
        ],
    }


def _classes(db: Session, course_id: UUID, user: User) -> list[dict]:
    """Every class of this course the asker may see, oldest first."""
    query = (
        select(Lecture, Note)
        .outerjoin(Note, Note.lecture_id == Lecture.id)
        .where(Lecture.course_id == course_id)
        .order_by(Lecture.created_at)
    )
    out: list[dict] = []
    for lecture, note in db.execute(query):
        approved = note is not None and note.status == NoteStatus.APPROVED
        # A student sees a class only once its notes are published. A teacher
        # sees their own drafts, and whether each is still waiting on them.
        if user.role != UserRole.TEACHER and not approved:
            continue
        out.append({
            "lecture_id": lecture.id,
            "title": lecture.title,
            "taught_on": lecture.created_at.date() if lecture.created_at else None,
            "note_id": note.id if note is not None else None,
            "notes_published": approved,
        })
    return out


def _ordered_units(db: Session, progress_units: list[dict],
                   version: UUID | None) -> list[dict]:
    """The modules in syllabus order, which is the order they are taught in.

    `course_progress` returns units keyed by topic, in topic order, and that is
    not reliably the order the syllabus lists them in. "Left behind" is a claim
    about order, so the order has to come from the syllabus itself.
    """
    rows = {}
    if version is not None:
        rows = {
            unit.id: unit
            for unit in db.scalars(
                select(SyllabusUnit)
                .where(SyllabusUnit.syllabus_document_id == version)
            )
        }

    def sort_key(indexed):
        index, unit = indexed
        row = rows.get(unit["id"])
        if row is None:
            # A unit the syllabus does not describe keeps the order it arrived
            # in. Sorting these by title would invent a teaching order, and
            # "left behind" is a claim about order — an alphabetical one would
            # tell a teacher they had skipped past something they had not
            # reached yet.
            return (1, index, 0)
        return (0, row.unit_number or 0, row.position or 0)

    units = []
    for _, unit in sorted(enumerate(progress_units), key=sort_key):
        row = rows.get(unit["id"])
        units.append({
            **unit,
            "number": row.number if row is not None else None,
            "unit_number": row.unit_number if row is not None else None,
            "classes": [],
            "left_behind": [],
            "started": any(topic["status"] in TAUGHT for topic in unit["topics"]),
            "finished": bool(unit["topics"]) and all(
                topic["status"] in TAUGHT for topic in unit["topics"]),
        })
    return units


def _attach_classes(units: list[dict], progress: dict, classes: list[dict]) -> None:
    """Put each class under every module it taught something in.

    A class is listed under more than one module when it taught across a
    boundary, which is what actually happens on the day a module ends — and
    hiding that would make the last class of a module disappear from the next
    one.
    """
    known = {item["lecture_id"]: item for item in classes}
    for unit in units:
        seen: list[UUID] = []
        for topic in unit["topics"]:
            for item in topic.get("history") or []:
                if item["status"] not in TAUGHT:
                    continue
                lecture_id = item.get("lecture_id")
                if lecture_id in known and lecture_id not in seen:
                    seen.append(lecture_id)
        unit["classes"] = [
            known[lecture_id] for lecture_id in
            sorted(seen, key=lambda i: (known[i]["taught_on"] or date.min, str(i)))
        ]


def _mark_left_behind(units: list[dict]) -> None:
    """Topics skipped in a module the teacher has already moved past.

    The rule is deliberately narrow. A topic is *left behind* only when its own
    module has been started and some **later** module has been started too: the
    teacher has moved on, so nothing in the ordinary run of teaching will bring
    them back to it.

    Everything else uncovered is simply not taught yet, which is the normal
    state of a course in progress and must not be reported as a problem. A
    dashboard that warns about every topic not yet reached is a dashboard
    nobody reads by week three.
    """
    for index, unit in enumerate(units):
        if not unit["started"]:
            continue
        moved_past = any(later["started"] for later in units[index + 1:])
        if not moved_past:
            continue
        unit["left_behind"] = [
            {"id": topic["id"], "title": topic["title"], "number": topic.get("number")}
            for topic in unit["topics"] if topic["status"] not in TAUGHT
        ]


def _days(classes: list[dict]) -> list[dict]:
    """The same classes by the day they were taught, newest day first.

    For the student who missed Tuesday: a course read by date, not by module.
    """
    by_day: dict[date, list[dict]] = defaultdict(list)
    for item in classes:
        if item["taught_on"] is not None:
            by_day[item["taught_on"]].append(item)
    return [
        {"date": day, "classes": by_day[day]}
        for day in sorted(by_day, reverse=True)
    ]
