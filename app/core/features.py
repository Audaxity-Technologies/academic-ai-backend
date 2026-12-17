"""What an institution can switch on and off, and the one place that decides.

`InstitutionSettings.features` existed from the start, written at creation with
`{"allow_ai_tutor": True, "enable_pyq": True}`, and was never read. Turning a flag
off did nothing, which is worse than having no flags at all: an administrator who
switched off the tutor would believe it was off.

So this module is the registry and the enforcement both:

- `FEATURES` is every switch that exists. The API serves it to the settings page,
  so the page never lists a feature the server does not know, and the server
  rejects a flag that is not in it.
- `require_feature` is a FastAPI dependency. It is attached where a router is
  mounted, so every endpoint of a feature is covered by one line and a new
  endpoint cannot be added outside the switch by accident.

What is deliberately *not* here, and why:

- Recording lectures, notes, courses, syllabus and sign-in. These are the product;
  an institution that turns them off has no product left, and the right control
  for that is not using it.
- Recording consent. It is not a feature but an obligation, and an administrator
  must not be able to switch it off from a settings page.
- Anything about the institution's own oversight pages. Visibility is the point of
  the institution role.

Turning a feature off hides it and refuses its endpoints. It never deletes data:
flashcards made before the switch are still there when it is turned back on.

Whose switch applies: the user's. A feature is off for a user when any institution
they are an active member of has turned it off — "off" from one institution means
off, rather than letting a second membership quietly re-enable it. A teacher who
belongs to no institution has everything on, which is what they had before.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

from fastapi import Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session


@dataclass(frozen=True)
class Feature:
    key: str
    label: str
    description: str
    # Who notices when it is off, so the settings page can say so.
    audience: str
    # Names the same switch had before this registry existed. An institution that
    # stored one keeps the meaning it chose.
    legacy_keys: tuple[str, ...] = ()


FEATURES: tuple[Feature, ...] = (
    Feature(
        "ai_tutor", "AI tutor",
        "Asking questions about lectures, typed or spoken, with answers drawn from "
        "the notes. Covers the live voice tutor.",
        "students and teachers", legacy_keys=("allow_ai_tutor",)),
    Feature(
        "practice_exams", "Practice exams",
        "Students sit generated practice papers on the topics their course has covered.",
        "students"),
    Feature(
        "previous_papers", "Previous-year papers",
        "Students upload past question papers to a private library and practise from "
        "the original questions.",
        "students", legacy_keys=("enable_pyq",)),
    Feature(
        "flashcards", "Flashcards",
        "Revision cards made from lecture notes.",
        "students"),
    Feature(
        "study_planner", "Study planner",
        "A revision schedule built from what a student still needs to cover.",
        "students"),
    Feature(
        "lecture_voice", "Lecture voice",
        "Notes read aloud, and the spoken lecture a set of notes can deliver.",
        "students"),
    Feature(
        "class_materials", "Class materials",
        "Slides and handouts generated for a planned class.",
        "teachers"),
    Feature(
        "announcements", "Announcements",
        "Notices to the class, written by the teacher or picked out of what was said "
        "in a lecture — a test on Thursday — for the teacher to approve.",
        "teachers and students"),
    Feature(
        "catch_up", "Catch-up",
        "A short route back for a student who missed a class.",
        "students"),
    Feature(
        "mastery", "Topic mastery",
        "Which topics each student is strong and weak on, for the student, and the "
        "class-wide view for the teacher.",
        "teachers and students"),
)

FEATURE_KEYS = frozenset(feature.key for feature in FEATURES)
_LEGACY = {legacy: feature.key for feature in FEATURES for legacy in feature.legacy_keys}


class UnknownFeature(ValueError):
    pass


def normalise(stored: dict | None) -> dict[str, bool]:
    """Every feature, on or off, from whatever an institution has stored.

    Missing means on: the flags were never enforced, so every institution has been
    running with everything on, and reading an absent key as off would switch
    features off under people who never chose that. Legacy names map to the
    current ones; a current name wins over its legacy name when both are present.
    Unknown keys are ignored here and refused on write.
    """
    result = {key: True for key in FEATURE_KEYS}
    stored = stored or {}
    for legacy, key in _LEGACY.items():
        if legacy in stored:
            result[key] = bool(stored[legacy])
    for key in FEATURE_KEYS:
        if key in stored:
            result[key] = bool(stored[key])
    return result


def validated(update: dict) -> dict[str, bool]:
    """A features update as it will be stored, or UnknownFeature.

    Legacy names are accepted and stored under their current name, so the old
    spelling disappears from the database as institutions save their settings.
    """
    clean: dict[str, bool] = {}
    for name, value in update.items():
        key = _LEGACY.get(name, name)
        if key not in FEATURE_KEYS:
            raise UnknownFeature(name)
        if not isinstance(value, bool):
            raise UnknownFeature(f"{name} must be true or false")
        clean[key] = value
    return clean


def catalogue() -> list[dict]:
    return [{k: v for k, v in asdict(feature).items() if k != "legacy_keys"}
            for feature in FEATURES]


def features_for_user(db: Session, user) -> dict[str, bool]:
    """What this user may use: off where any of their institutions turned it off."""
    from app.models.institution import InstitutionMembership, InstitutionSettings

    rows = db.scalars(
        select(InstitutionSettings.features)
        .join(InstitutionMembership,
              InstitutionMembership.institution_id == InstitutionSettings.institution_id)
        .where(InstitutionMembership.user_id == user.id,
               InstitutionMembership.status == "active")
    ).all()
    result = {key: True for key in FEATURE_KEYS}
    for stored in rows:
        for key, on in normalise(stored).items():
            result[key] = result[key] and on
    return result


def label(key: str) -> str:
    for feature in FEATURES:
        if feature.key == key:
            return feature.label
    return key


def require_feature(key: str):
    """A dependency that refuses the request when `key` is off for this user.

    403, not 404: the endpoint exists, and saying the institution turned it off
    tells the person who to ask, where "not found" would send them looking for a bug.
    """
    if key not in FEATURE_KEYS:
        # A typo here would silently gate nothing. Fail at import instead.
        raise UnknownFeature(key)

    # The same functions the routers use. FastAPI caches a dependency per request
    # by function identity, so the other get_db in app.database.session would open
    # a second database session on every gated request.
    from app.database.dependencies.auth import get_current_user
    from app.database.dependencies.database import get_db

    def dependency(db: Session = Depends(get_db), user=Depends(get_current_user)):
        if not features_for_user(db, user).get(key, True):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Your institution has turned off {label(key)}. "
                       "Ask an administrator if you need it.",
            )

    # Lets a test find which switch guards a route without calling it.
    dependency.__feature__ = key
    return dependency
