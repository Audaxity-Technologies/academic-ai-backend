"""The one place that knows which student routes exist.

Every link the API hands the interface is built here. The reason is a rule from the
brief: nothing may point at a feature that is not built. Keeping the route table in a
single module means a link cannot quietly outlive the page it names, and adding a page
is one edit rather than a search through six services.

Routes that exist today are listed in `ROUTES`. Anything a service wants to link to and
cannot find falls back to the course page, which always exists, rather than producing a
URL that leads nowhere.
"""
from uuid import UUID

# The student application's current route table. Extend this when a page ships.
ROUTES = {
    "home": "/workspace",
    "courses": "/workspace/courses",
    "course": "/workspace/courses/{course_id}",
    "notes": "/workspace/notes",
    "note": "/workspace/notes/{note_id}",
    "bookmarks": "/workspace/bookmarks",
    "notifications": "/workspace/notifications",
    "profile": "/workspace/profile",
    "progress": "/workspace/progress",
}


def home() -> str:
    return ROUTES["home"]


def courses() -> str:
    return ROUTES["courses"]


def course(course_id: UUID | None) -> str:
    """The course workspace, which holds practice, flashcards, planning and mastery."""
    if course_id is None:
        return ROUTES["courses"]
    return ROUTES["course"].format(course_id=course_id)


def note(note_id: UUID) -> str:
    return ROUTES["note"].format(note_id=note_id)


def course_tab(course_id: UUID | None, tab: str) -> str:
    """A tab of the course workspace, which selects itself from the query string."""
    if course_id is None:
        return ROUTES["courses"]
    return f"{course(course_id)}?tab={tab}"


def topic(course_id: UUID | None, topic_id: UUID) -> str:
    """A topic's standing, which lives in the course's understanding tab."""
    if course_id is None:
        return ROUTES["courses"]
    return f"{course(course_id)}?tab=mastery&topic={topic_id}"


def practice(course_id: UUID | None, topic_id: UUID | None = None) -> str:
    if course_id is None:
        return ROUTES["courses"]
    link = f"{course(course_id)}?tab=practice"
    return f"{link}&topic={topic_id}" if topic_id else link


def flashcards(course_id: UUID | None) -> str:
    return course_tab(course_id, "flashcards")


def planner(course_id: UUID | None) -> str:
    return course_tab(course_id, "planner")


def progress() -> str:
    return ROUTES["progress"]


def notifications() -> str:
    return ROUTES["notifications"]
