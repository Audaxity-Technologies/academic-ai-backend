"""Who teaches here, and what each of them is carrying.

The delivery dashboard is organised by course, which answers "which course needs
me this week" and silently fails to answer "how is each of my teachers doing" —
the question the person accountable for a department actually walks in with. A
teacher whose courses are all fine never appears; a teacher carrying no course at
all cannot appear, because there is no row to carry their name.

This module answers the second question, under the rules `delivery_health_service`
already sets out and for the same reasons:

* **No score and no league table.** Nobody is given a number that stands for how
  good they are, and the list is ordered by name, not by anything that could be
  read as a ranking. A ranking computed from partial data is a management artefact,
  and it makes a teacher's incentive to avoid recording work rather than to do it.
* **Facts, not judgements.** Each teacher carries the same plain counts the course
  rows carry — classes taught, classes published, when they last taught. Whether
  that is good is the reader's call; they know things this system does not, such
  as who has been on leave.
* **A teacher with nothing is listed, not omitted.** Someone with no course
  assigned is the single most invisible case today and often the most worth
  knowing about. They appear with "no courses assigned" said plainly.
* **Nothing about individual students.** Student counts are per course and
  aggregate, exactly as the dashboard already reports them.

Scope is the same one every other institutional read uses, and it is what stops
this from becoming a staff directory for anybody who can call the endpoint. The
courses come from `collect`, which is already filtered. The staff who carry no
course are added only for a viewer who can see the whole institution — a
department head sees the teachers of their department's courses and is not handed
a roster of everyone else. A member with no oversight at all, which is what a
student is, sees nobody: they have permission to call this and nothing to read
through it, exactly as `institution_scope` intends.
"""
from __future__ import annotations

from datetime import date
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.constants import UserRole
from app.models.institution import InstitutionMembership
from app.models.user import User
from app.services.delivery_repository import collect
from app.services.institution_scope import resolve_scope

# Membership roles that mean "this person oversees teaching". The plain member role
# is not one of them: it is what a student carries too, so it cannot stand for staff
# on its own. A teacher is found by their account role instead, because that is what
# the rest of the system uses to decide who may teach.
OVERSIGHT_ROLES = ("owner", "administrator", "staff")


def _staff_members(db: Session, institution_id: UUID) -> list[User]:
    """Everyone in this institution who could be carrying teaching.

    Includes the heads themselves: a head of department who also teaches a course
    is extremely common, and leaving them out of their own staff list is how their
    own backlog goes unnoticed.
    """
    rows = db.execute(
        select(User, InstitutionMembership.role)
        .join(InstitutionMembership, InstitutionMembership.user_id == User.id)
        .where(InstitutionMembership.institution_id == institution_id,
               InstitutionMembership.status == "active")
    ).all()
    staff = []
    for user, role in rows:
        role_name = str(getattr(role, "value", role)).lower()
        teaches = str(getattr(user.role, "value", user.role)).lower() == \
            str(UserRole.TEACHER.value).lower()
        # Either they oversee teaching here, or their account is a teaching one.
        # A teacher is ordinarily a plain member of the institution, so the
        # membership role alone would miss exactly the people this list is for.
        if role_name in OVERSIGHT_ROLES or teaches:
            staff.append(user)
    return staff


_BASIS = (
    "Counted from classes recorded and notes approved, for the courses you can see. "
    "These are facts about courses, not a score for a person: someone may have been "
    "on leave, or teaching somewhere this system does not cover."
)


def _last(course: dict) -> date | None:
    """When this course was last taught. `collect` gives the dates, not the max."""
    dates = [when for when in (course.get("lecture_dates") or []) if when]
    if not dates:
        return None
    newest = max(dates)
    return newest.date() if hasattr(newest, "date") else newest


def _name(user: User) -> str:
    return user.full_name or user.email or "Unnamed member"


def teaching_staff(db: Session, context, today: date | None = None) -> dict:
    """Every teacher in view, named, with the courses they carry.

    Courses come from `collect`, the same reader the dashboard uses, so a teacher's
    figures here and their course's figures there cannot disagree — and a viewer
    whose scope is one department sees that department's teaching only.
    """
    scope = resolve_scope(db, context)
    if getattr(scope, "unscoped_member", False):
        # Permission to call this, nothing to see through it. Returning the staff
        # list here would hand every member, students included, a directory of who
        # teaches what.
        return {"people": [], "teaching": 0, "without_courses": 0,
                "basis": _BASIS, "scope_restricted": True}

    courses = collect(db, context)

    by_teacher: dict[str, list[dict]] = {}
    names: dict[str, str] = {}
    for course in courses:
        teacher_id = course.get("teacher_id")
        key = str(teacher_id) if teacher_id else ""
        names.setdefault(key, course.get("teacher") or "Not assigned")
        by_teacher.setdefault(key, []).append(course)

    # Staff carrying no course are added only for a viewer who sees the whole
    # institution. A department head's list is their department's teaching; an
    # unassigned colleague elsewhere is not theirs to be shown.
    if getattr(scope, "institution_wide", False):
        for user in _staff_members(db, context.institution_id):
            key = str(user.id)
            names.setdefault(key, _name(user))
            by_teacher.setdefault(key, [])

    people = []
    for key, owned in by_teacher.items():
        taught = sum(c["lectures"] for c in owned)
        published = sum(c["published"] for c in owned)
        last = [when for c in owned for when in (_last(c),) if when]
        people.append({
            "teacher_id": key or None,
            "name": names.get(key) or "Not assigned",
            "courses": [
                {
                    "course_id": str(c["id"]),
                    "code": c.get("code"),
                    "name": c.get("name"),
                    "lectures": c["lectures"],
                    "published": c["published"],
                    # The backlog is the actionable number: taught, but students
                    # cannot revise it yet.
                    "backlog": max(0, c["lectures"] - c["published"]),
                    "students": c.get("students"),
                    "last_lecture": (_last(c).isoformat() if _last(c) else None),
                    "has_syllabus": bool(c.get("has_syllabus")),
                }
                for c in sorted(owned, key=lambda c: (c.get("code") or ""))
            ],
            "course_count": len(owned),
            "lectures": taught,
            "published": published,
            "backlog": max(0, taught - published),
            "last_lecture": max(last).isoformat() if last else None,
        })

    # By name. Deliberately not by any figure: ordering a list of colleagues by a
    # number is a ranking whatever the column is called.
    people.sort(key=lambda person: person["name"].lower())

    return {
        "people": people,
        "teaching": sum(1 for p in people if p["course_count"]),
        "without_courses": sum(1 for p in people if not p["course_count"]),
        "basis": _BASIS,
        "scope_restricted": not getattr(scope, "institution_wide", False),
    }
