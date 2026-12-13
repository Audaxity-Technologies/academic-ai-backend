"""A course by module and by day, and what was left behind.

The claim worth testing is the narrow one: a topic is *left behind* only when
its module was started and a later module was started too. Everything else
uncovered is a course in progress, and reporting that as a gap produces a
dashboard nobody reads by week three.
"""
import os
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

if os.getenv("AUDAXITY_DATABASE_INTEGRATION") != "1":
    os.environ.setdefault("DATABASE_URL",
                          "postgresql+psycopg://test:test@localhost/audaxity_test_unused")
os.environ["JWT_SECRET_KEY"] = "audaxity-test-only-not-a-real-secret"

from app.core.constants import NoteStatus, UserRole
from app.services import course_modules as mod


def _topic(title, status, lecture_ids=()):
    return {
        "id": uuid4(), "title": title, "status": status, "number": None,
        "history": [{"lecture_id": lid, "status": status} for lid in lecture_ids],
    }


def _unit(title, topics):
    return {"id": uuid4(), "title": title, "topics": topics}


def _units(*units):
    """Through `_ordered_units` with no syllabus rows, so order is as given."""
    db = Mock()
    db.scalars.return_value = []
    return mod._ordered_units(db, list(units), version=None)


# -- what counts as left behind --------------------------------------------


def test_a_topic_skipped_in_a_module_already_moved_past_is_left_behind():
    first = _unit("Kinematics", [_topic("Projectiles", "covered"),
                                 _topic("Relative motion", "not_covered")])
    second = _unit("Dynamics", [_topic("Newton's laws", "covered")])
    units = _units(first, second)

    mod._mark_left_behind(units)

    assert [t["title"] for t in units[0]["left_behind"]] == ["Relative motion"]
    # The module being taught now has gaps too, and they are not a problem.
    assert units[1]["left_behind"] == []


def test_nothing_is_left_behind_while_the_course_is_simply_in_progress():
    """The commonest state of a course must produce no warnings at all."""
    units = _units(
        _unit("Kinematics", [_topic("Projectiles", "covered"),
                             _topic("Relative motion", "not_covered")]),
        _unit("Dynamics", [_topic("Newton's laws", "not_covered")]),
    )

    mod._mark_left_behind(units)

    assert all(not unit["left_behind"] for unit in units)


def test_a_module_never_started_is_not_left_behind():
    """Skipping ahead is a choice; a module not begun is not a gap in one."""
    units = _units(
        _unit("Kinematics", [_topic("Projectiles", "not_covered")]),
        _unit("Dynamics", [_topic("Newton's laws", "covered")]),
    )

    mod._mark_left_behind(units)

    assert units[0]["left_behind"] == []


def test_a_mentioned_topic_still_counts_as_left_behind():
    """"Mentioned" is exactly the kind a teacher thinks they covered.

    `partially_covered` counts as taught; `mentioned` does not, because a
    student who was there would not call it taught either.
    """
    units = _units(
        _unit("Kinematics", [_topic("Projectiles", "covered"),
                             _topic("Relative motion", "mentioned")]),
        _unit("Dynamics", [_topic("Newton's laws", "covered")]),
    )

    mod._mark_left_behind(units)

    assert [t["title"] for t in units[0]["left_behind"]] == ["Relative motion"]


def test_partly_covered_counts_as_taught():
    units = _units(
        _unit("Kinematics", [_topic("Projectiles", "partially_covered")]),
        _unit("Dynamics", [_topic("Newton's laws", "covered")]),
    )

    mod._mark_left_behind(units)

    assert units[0]["left_behind"] == []
    assert units[0]["finished"] is True


# -- modules in the order they are taught ----------------------------------


def test_modules_are_ordered_by_the_syllabus_not_by_topic_order():
    """"Left behind" is a claim about order, so the order must be the real one."""
    second = _unit("Dynamics", [_topic("Newton", "covered")])
    first = _unit("Kinematics", [_topic("Projectiles", "not_covered")])
    rows = [SimpleNamespace(id=first["id"], unit_number=1, position=1,
                            title="Kinematics", number="I"),
            SimpleNamespace(id=second["id"], unit_number=2, position=2,
                            title="Dynamics", number="II")]
    db = Mock()
    db.scalars.return_value = rows

    units = mod._ordered_units(db, [second, first], version=uuid4())

    assert [unit["title"] for unit in units] == ["Kinematics", "Dynamics"]
    assert units[0]["number"] == "I"


def test_topics_with_no_module_sort_last():
    """They belong to no module, so they cannot be moved past."""
    loose = _unit("Manual topics", [_topic("Stray", "not_covered")])
    real = _unit("Kinematics", [_topic("Projectiles", "covered")])
    db = Mock()
    db.scalars.return_value = [SimpleNamespace(
        id=real["id"], unit_number=1, position=1, title="Kinematics", number="I")]

    units = mod._ordered_units(db, [loose, real], version=uuid4())

    assert [unit["title"] for unit in units] == ["Kinematics", "Manual topics"]


# -- which classes belong to a module --------------------------------------


def test_a_class_that_taught_across_a_boundary_appears_in_both_modules():
    """Otherwise the last class of a module vanishes from the next one."""
    crossover = uuid4()
    units = _units(
        _unit("Kinematics", [_topic("Projectiles", "covered", [crossover])]),
        _unit("Dynamics", [_topic("Newton", "covered", [crossover])]),
    )
    classes = [{"lecture_id": crossover, "title": "Class 7",
                "taught_on": datetime.now(UTC).date(), "note_id": uuid4(),
                "notes_published": True}]

    mod._attach_classes(units, {}, classes)

    assert [c["title"] for c in units[0]["classes"]] == ["Class 7"]
    assert [c["title"] for c in units[1]["classes"]] == ["Class 7"]


def test_a_class_that_only_mentioned_a_topic_is_not_listed_under_it():
    stray = uuid4()
    units = _units(_unit("Kinematics", [_topic("Projectiles", "mentioned", [stray])]))
    classes = [{"lecture_id": stray, "title": "Class 1", "taught_on": None,
                "note_id": None, "notes_published": True}]

    mod._attach_classes(units, {}, classes)

    assert units[0]["classes"] == []


# -- the day a student missed ----------------------------------------------


def test_days_are_newest_first_and_hold_every_class_of_that_day():
    today = datetime.now(UTC).date()
    yesterday = today - timedelta(days=1)
    classes = [
        {"lecture_id": uuid4(), "title": "Morning", "taught_on": yesterday,
         "note_id": None, "notes_published": True},
        {"lecture_id": uuid4(), "title": "Afternoon", "taught_on": yesterday,
         "note_id": None, "notes_published": True},
        {"lecture_id": uuid4(), "title": "Today", "taught_on": today,
         "note_id": None, "notes_published": True},
    ]

    days = mod._days(classes)

    assert [day["date"] for day in days] == [today, yesterday]
    assert len(days[1]["classes"]) == 2


def test_a_class_with_no_date_is_left_out_of_the_day_view():
    """A day view invents nothing: a class with no date belongs to no day."""
    classes = [{"lecture_id": uuid4(), "title": "Undated", "taught_on": None,
                "note_id": None, "notes_published": True}]
    assert mod._days(classes) == []


# -- who sees which classes -------------------------------------------------


def _class_rows(db, rows):
    db.execute.return_value = rows
    return db


def test_a_student_sees_only_classes_whose_notes_are_published():
    lecture = SimpleNamespace(id=uuid4(), title="Draft class",
                              created_at=datetime.now(UTC))
    note = SimpleNamespace(id=uuid4(), status=NoteStatus.DRAFT)
    db = _class_rows(Mock(), [(lecture, note)])

    classes = mod._classes(db, uuid4(), SimpleNamespace(role=UserRole.STUDENT))

    assert classes == []


def test_a_teacher_sees_their_drafts_and_that_they_are_unpublished():
    lecture = SimpleNamespace(id=uuid4(), title="Draft class",
                              created_at=datetime.now(UTC))
    note = SimpleNamespace(id=uuid4(), status=NoteStatus.DRAFT)
    db = _class_rows(Mock(), [(lecture, note)])

    classes = mod._classes(db, uuid4(), SimpleNamespace(role=UserRole.TEACHER))

    assert len(classes) == 1
    assert classes[0]["notes_published"] is False
