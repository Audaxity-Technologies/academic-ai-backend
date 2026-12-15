"""What oversight may learn about students, and what it must never be told.

The withholding rule is the point of this file. A head of department needs to see how a
class is getting on; they must not be able to read one student's record out of it.
"""
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.models.topic_mastery import DEVELOPING, INSUFFICIENT_EVIDENCE
from app.services import student_oversight_service as oversight
from app.services.topic_mastery_service import MasteryThresholds

NOW = datetime(2026, 12, 15, tzinfo=UTC)
T = MasteryThresholds()


def _row(user, topic, mastery, *, category=DEVELOPING, days_ago=1):
    return SimpleNamespace(user_id=user, topic_id=topic, estimated_mastery=mastery,
                           category=category,
                           last_attempt_at=NOW - timedelta(days=days_ago))


def _run(rows, enrolled, titles=None, minimum=5):
    course = {"id": uuid4(), "code": "C1", "name": "Course", "teacher": "A Teacher",
              "coverage": 0.4}
    return oversight.course_progress(course, set(enrolled), rows, titles or {},
                                     minimum, T, NOW)


def test_a_small_group_is_withheld_entirely():
    topic, students = uuid4(), [uuid4() for _ in range(4)]
    answer = _run([_row(s, topic, 0.2) for s in students], students)
    assert answer["assessed"] == 4
    assert answer["reportable"] is False
    assert answer["average_mastery"] is None
    assert answer["bands"] is None
    assert answer["weakest_topics"] == []


def test_a_large_enough_group_is_split_into_bands():
    topic, students = uuid4(), [uuid4() for _ in range(6)]
    levels = [0.1, 0.3, 0.55, 0.65, 0.8, 0.9]
    answer = _run([_row(s, topic, v) for s, v in zip(students, levels)], students)
    assert answer["bands"] == {"needs_support": 2, "getting_there": 2, "secure": 2}
    assert answer["average_mastery"] == pytest.approx(0.55)


def test_a_weak_topic_needs_its_own_group_and_not_just_the_courses():
    # Five students are assessed on the course, but only two on the second topic.
    # Naming it would publish those two students' results.
    shared, rare = uuid4(), uuid4()
    students = [uuid4() for _ in range(5)]
    rows = ([_row(s, shared, 0.4) for s in students]
            + [_row(s, rare, 0.1) for s in students[:2]])
    answer = _run(rows, students, {shared: "Shared", rare: "Rare"})
    assert [t["title"] for t in answer["weakest_topics"]] == ["Shared"]


def test_one_busy_student_does_not_outweigh_the_rest():
    busy, others = uuid4(), [uuid4() for _ in range(4)]
    topics = [uuid4() for _ in range(10)]
    rows = [_row(busy, t, 1.0) for t in topics] + [_row(s, topics[0], 0.0)
                                                  for s in others]
    assert _run(rows, [busy, *others])["average_mastery"] == pytest.approx(0.2)


def test_thin_evidence_counts_as_practice_but_not_as_a_result():
    topic, students = uuid4(), [uuid4() for _ in range(5)]
    answer = _run([_row(s, topic, 0.0, category=INSUFFICIENT_EVIDENCE)
                   for s in students], students)
    assert answer["practised_recently"] == 5
    assert answer["assessed"] == 0 and answer["average_mastery"] is None


def test_old_practice_is_not_called_recent():
    topic, student = uuid4(), uuid4()
    answer = _run([_row(student, topic, 0.5, days_ago=30)], [student])
    assert answer["practised_recently"] == 0


def test_a_member_with_no_oversight_is_given_nothing(monkeypatch):
    monkeypatch.setattr(oversight, "collect", lambda db, context: [])
    monkeypatch.setattr(oversight, "minimum_group", lambda db, iid: 5)
    monkeypatch.setattr(oversight, "resolve_scope",
                        lambda db, c: SimpleNamespace(institution_wide=False))
    answer = oversight.student_oversight(
        None, SimpleNamespace(institution_id=uuid4()), NOW)
    assert answer["courses"] == []
    assert answer["totals"]["enrolled"] == 0
    assert answer["scope_restricted"] is True


def test_the_answer_never_identifies_a_student():
    topic, students = uuid4(), [uuid4() for _ in range(6)]
    rendered = repr(_run([_row(s, topic, 0.4) for s in students], students))
    assert not any(str(s) in rendered for s in students)


def test_an_institution_may_raise_the_floor_but_not_lower_it():
    db = SimpleNamespace(scalar=lambda stmt: 10)
    assert oversight.minimum_group(db, uuid4()) == 10
    db = SimpleNamespace(scalar=lambda stmt: 1)
    assert oversight.minimum_group(db, uuid4()) == 5
