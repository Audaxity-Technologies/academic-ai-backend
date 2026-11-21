"""The home screen must not claim personal history it does not have.

Found by signing in as a student who had never opened anything: the "Continue
learning" panel listed four notes and invited them to pick back up. Nothing in this
system records which notes a student has read, so that was a statement about the
student derived entirely from when their teacher last edited a file.
"""
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

from app.services import student_dashboard_service as dash


def test_notes_are_never_reported_as_personal_history():
    """The flag exists so the interface cannot quietly start claiming otherwise."""
    result = dash.continue_learning(Mock(), SimpleNamespace(id=uuid4()), [])
    assert result["notes_are_personal"] is False


def test_having_material_is_not_having_history():
    """Two different questions, and the dashboard asks the right one of each.

    `has_material` answers "has a teacher published anything". `has_history`
    answers "has this student done anything". A course full of notes and a
    student who has never opened one is material without history, and the panel
    must say so.
    """
    note = SimpleNamespace(
        id=uuid4(), title="Moment of inertia", updated_at=None, status=None,
    )
    lecture = SimpleNamespace(id=uuid4(), title="Lecture 1")
    course = SimpleNamespace(id=uuid4(), name="Physics")

    db = Mock()
    db.execute.return_value.all.return_value = [(note, lecture, course)]
    db.scalar.return_value = None   # no practice set: no personal history

    result = dash.continue_learning(
        db, SimpleNamespace(id=uuid4(), role=None), [course.id])

    assert result["notes"], "the teacher's latest material should still be offered"
    assert result["has_material"] is True
    # The point of the fix: notes present, history absent.
    assert result["has_history"] is False


def test_a_practice_set_is_real_history():
    """Practice is filtered by user_id, so it genuinely is this student's."""
    exam = SimpleNamespace(
        id=uuid4(), course_id=uuid4(), difficulty="medium",
        questions=[1, 2, 3], created_at=None, result=None,
    )
    db = Mock()
    db.execute.return_value.all.return_value = []
    db.scalar.return_value = exam

    result = dash.continue_learning(
        db, SimpleNamespace(id=uuid4(), role=None), [exam.course_id])

    assert result["has_history"] is True
    assert result["practice"]["questions"] == 3
    # Unsubmitted, so no score is invented for it.
    assert result["practice"]["score"] is None
