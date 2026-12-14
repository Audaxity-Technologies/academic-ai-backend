"""Who the HOD can see, and who they cannot.

Two properties matter here. A teacher carrying no course must appear, because
their invisibility is the thing this endpoint exists to fix. And a member with no
oversight — which is what every student is — must see nobody at all, because the
same endpoint would otherwise hand out a staff directory.
"""
from datetime import date, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.services import teaching_staff_service as staff


class _Scope:
    def __init__(self, wide=False, unscoped=False):
        self.institution_wide = wide
        self.unscoped_member = unscoped
        self.group_ids = set()


def _course(teacher_id, teacher, *, code="C1", lectures=4, published=4, dates=None):
    return {
        "id": uuid4(), "code": code, "name": f"{code} name",
        "teacher": teacher, "teacher_id": teacher_id,
        "students": 3, "lectures": lectures, "published": published,
        "lecture_dates": dates if dates is not None else [datetime(2026, 12, 13)],
        "published_dates": [], "has_syllabus": True, "coverage": 0.3,
        "term_start": None, "term_end": None,
    }


def _run(monkeypatch, courses, members, scope):
    monkeypatch.setattr(staff, "collect", lambda db, context: courses)
    monkeypatch.setattr(staff, "resolve_scope", lambda db, context: scope)
    monkeypatch.setattr(staff, "_staff_members", lambda db, iid: members)
    context = SimpleNamespace(institution_id=uuid4(), user_id=uuid4(), role="owner")
    return staff.teaching_staff(None, context)


def _member(name, role="teacher"):
    return SimpleNamespace(id=uuid4(), full_name=name, email=f"{name}@x.example",
                           role=role)


# ---- a member with no oversight sees nobody -----------------------------------


def test_a_member_with_no_oversight_sees_no_staff_at_all(monkeypatch):
    # This is every student. They may call the endpoint; there is nothing for
    # them to read through it. Anything else is a staff directory for the school.
    answer = _run(monkeypatch,
                  [_course(uuid4(), "Vikram Menon")],
                  [_member("Priya Nair")],
                  _Scope(unscoped=True))
    assert answer["people"] == []
    assert answer["teaching"] == 0 and answer["without_courses"] == 0
    assert answer["scope_restricted"] is True


def test_the_unscoped_answer_carries_no_names_anywhere_in_it(monkeypatch):
    answer = _run(monkeypatch,
                  [_course(uuid4(), "Vikram Menon")],
                  [_member("Priya Nair")],
                  _Scope(unscoped=True))
    rendered = repr(answer)
    assert "Vikram" not in rendered and "Priya" not in rendered


# ---- a teacher carrying nothing is still named --------------------------------


def test_a_teacher_with_no_course_appears_for_an_institution_wide_viewer(monkeypatch):
    # The case the course-shaped dashboard cannot show at all: there is no course
    # row to carry their name, so today they simply are not there.
    answer = _run(monkeypatch,
                  [_course(uuid4(), "Vikram Menon")],
                  [_member("Priya Nair")],
                  _Scope(wide=True))
    names = [person["name"] for person in answer["people"]]
    assert "Priya Nair" in names
    assert answer["without_courses"] == 1
    priya = next(p for p in answer["people"] if p["name"] == "Priya Nair")
    assert priya["courses"] == [] and priya["course_count"] == 0
    assert priya["last_lecture"] is None


def test_a_department_head_is_not_handed_staff_from_outside_their_scope(monkeypatch):
    # Their courses are scoped by `collect`; an unassigned colleague elsewhere in
    # the institution is not theirs to see.
    answer = _run(monkeypatch,
                  [_course(uuid4(), "Vikram Menon")],
                  [_member("Someone Elsewhere")],
                  _Scope(wide=False))
    names = [person["name"] for person in answer["people"]]
    assert names == ["Vikram Menon"]
    assert answer["scope_restricted"] is True


# ---- no league table ----------------------------------------------------------


def test_people_are_ordered_by_name_and_never_by_a_figure(monkeypatch):
    # Ordering colleagues by a number is a ranking whatever the column is called.
    busy = uuid4()
    quiet = uuid4()
    answer = _run(monkeypatch, [
        _course(busy, "Zara Khan", code="Z1", lectures=40, published=40),
        _course(quiet, "Aarav Shah", code="A1", lectures=1, published=0),
    ], [], _Scope(wide=True))
    assert [p["name"] for p in answer["people"]] == ["Aarav Shah", "Zara Khan"]


def test_nobody_is_given_a_score(monkeypatch):
    answer = _run(monkeypatch, [_course(uuid4(), "Vikram Menon")], [],
                  _Scope(wide=True))
    person = answer["people"][0]
    for banned in ("score", "rating", "rank", "percentile", "grade", "performance"):
        assert not any(banned in key for key in person), key


# ---- the figures themselves ---------------------------------------------------


def test_a_teachers_totals_are_the_sum_of_their_courses(monkeypatch):
    who = uuid4()
    answer = _run(monkeypatch, [
        _course(who, "Vikram Menon", code="A", lectures=4, published=4),
        _course(who, "Vikram Menon", code="B", lectures=6, published=2),
    ], [], _Scope(wide=True))
    person = answer["people"][0]
    assert person["course_count"] == 2
    assert person["lectures"] == 10 and person["published"] == 6
    # The actionable number: taught, but students cannot revise it yet.
    assert person["backlog"] == 4


def test_the_last_class_is_the_most_recent_across_their_courses(monkeypatch):
    who = uuid4()
    answer = _run(monkeypatch, [
        _course(who, "V", code="A", dates=[datetime(2026, 11, 1)]),
        _course(who, "V", code="B", dates=[datetime(2026, 12, 9)]),
    ], [], _Scope(wide=True))
    assert answer["people"][0]["last_lecture"] == "2026-12-09"


def test_a_course_never_taught_reports_no_last_class_rather_than_a_date(monkeypatch):
    answer = _run(monkeypatch,
                  [_course(uuid4(), "V", lectures=0, published=0, dates=[])],
                  [], _Scope(wide=True))
    assert answer["people"][0]["last_lecture"] is None


def test_courses_are_listed_in_a_stable_order(monkeypatch):
    who = uuid4()
    answer = _run(monkeypatch, [
        _course(who, "V", code="ZZ9"), _course(who, "V", code="AA1"),
    ], [], _Scope(wide=True))
    assert [c["code"] for c in answer["people"][0]["courses"]] == ["AA1", "ZZ9"]


def test_the_basis_says_these_are_not_judgements_of_a_person(monkeypatch):
    answer = _run(monkeypatch, [_course(uuid4(), "V")], [], _Scope(wide=True))
    assert "not a score for a person" in answer["basis"]
