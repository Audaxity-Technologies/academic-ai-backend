"""A highlight is one student's own reading, and it never points at air.

The two properties worth pinning are the ones that would be invisible if they broke:
a highlight belonging to another student must be unreachable, and a highlight whose
notes have moved must be reported rather than drawn over different words.
"""
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.models.note_highlight import MAX_PER_NOTE, MAX_QUOTE
from app.services import note_highlight_service as marks

NOTE = {
    "title": "Dynamic programming",
    "summary": "Solve each subproblem once.",
    "learning_objectives": ["Spot overlapping subproblems"],
    "sections": [
        {
            "heading": "Memoisation",
            "explanation": "Store the answer the first time it is computed.",
            "formulas": ["T(n) = T(n-1) + O(1)"],
            "definitions": [{"term": "Memo table", "definition": "Where answers live"}],
        },
    ],
    "questions_and_answers": [{"question": "Why?", "answer": "Because."}],
    "revision_summary": "Once, not many times.",
}


def note(updated=None):
    return SimpleNamespace(id=uuid4(), content=NOTE, lecture_id=uuid4(),
                           updated_at=updated or datetime(2026, 3, 1, tzinfo=UTC))


# ---- an anchor must be one the note actually has ------------------------------


def test_every_element_of_the_note_can_be_highlighted():
    for anchor in ("title", "summary", "objective:0", "section:0",
                   "section:0.formula:0", "section:0.definition:0", "qa:0",
                   "revision"):
        assert marks.checked_anchor(note(), anchor) == anchor


def test_an_anchor_the_note_does_not_have_is_refused():
    # The same guarantee a lecture beat gets, from the same definition: a
    # highlight cannot point at an element that is not there.
    for anchor in ("section:9", "section:0.diagram", "made:up", ""):
        with pytest.raises(HTTPException) as caught:
            marks.checked_anchor(note(), anchor)
        assert caught.value.status_code == 422


def test_a_note_with_no_content_offers_nothing_to_highlight():
    empty = SimpleNamespace(id=uuid4(), content=None)
    with pytest.raises(HTTPException):
        marks.checked_anchor(empty, "title")


# ---- drift ---------------------------------------------------------------------


def _mark(revision, **over):
    base = dict(id=uuid4(), note_id=uuid4(), course_id=uuid4(), anchor="section:0",
                start_offset=0, end_offset=12, quote="Store the an", kind="important",
                note=None, note_revision=revision,
                created_at=datetime(2026, 3, 1, tzinfo=UTC))
    base.update(over)
    return SimpleNamespace(**base)


def test_a_highlight_is_not_drifted_while_its_notes_are_unchanged():
    when = datetime(2026, 3, 1, tzinfo=UTC)
    assert marks.describe(_mark(when), note(updated=when))["drifted"] is False


def test_editing_the_notes_after_marking_makes_a_highlight_drifted():
    when = datetime(2026, 3, 1, tzinfo=UTC)
    later = when + timedelta(minutes=1)
    assert marks.describe(_mark(when), note(updated=later))["drifted"] is True


def test_drift_is_not_claimed_when_there_is_nothing_to_compare():
    # An older row with no recorded revision must not be reported as drifted:
    # saying "your notes changed" when nobody knows is worse than saying nothing.
    assert marks.describe(_mark(None), note())["drifted"] is False
    assert marks.describe(_mark(datetime(2026, 3, 1, tzinfo=UTC)))["drifted"] is False


def test_the_quote_is_returned_so_the_page_can_check_it_itself():
    # Drift is the server's hint; the page still re-checks the words before it
    # draws anything, and it needs them to do that.
    described = marks.describe(_mark(None))
    assert described["quote"] == "Store the an"
    assert described["start_offset"] == 0 and described["end_offset"] == 12


# ---- a highlight belongs to one student ---------------------------------------


class _Db:
    """Enough of a session to see which query was actually issued."""

    def __init__(self, result=None):
        self.result = result
        self.filters: list = []

    def scalar(self, statement):
        self.filters.append(str(statement))
        return self.result


def test_another_students_highlight_is_not_found_rather_than_forbidden():
    # Filtered on the owner inside the query, so someone else's highlight is
    # indistinguishable from one that does not exist. A 403 would confirm it is
    # there and whose it is.
    db = _Db(result=None)
    user = SimpleNamespace(id=uuid4())
    with pytest.raises(HTTPException) as caught:
        marks.owned(db, user, uuid4())
    assert caught.value.status_code == 404


def test_the_owner_is_part_of_the_lookup_not_a_check_afterwards():
    db = _Db(result=None)
    user = SimpleNamespace(id=uuid4())
    with pytest.raises(HTTPException):
        marks.owned(db, user, uuid4())
    # The WHERE clause itself must mention the owner.
    assert "user_id" in db.filters[0]


# ---- what may be changed afterwards -------------------------------------------


def test_the_passage_itself_cannot_be_edited():
    # Only the mark and the student's own words are editable. If the text could
    # move, `quote` would stop meaning "the words that were marked".
    from app.api.v1.note_highlights import EditHighlight

    assert set(EditHighlight.model_fields) == {"kind", "note"}


def test_a_new_highlight_carries_the_renderers_coordinates():
    from app.api.v1.note_highlights import NewHighlight

    assert set(NewHighlight.model_fields) == {
        "anchor", "start_offset", "end_offset", "quote", "kind", "note"}


def test_a_selection_of_nothing_is_refused():
    from app.api.v1.note_highlights import NewHighlight
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        NewHighlight(anchor="title", start_offset=0, end_offset=1, quote="")


def test_a_passage_longer_than_a_passage_is_refused():
    from app.api.v1.note_highlights import NewHighlight
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        NewHighlight(anchor="title", start_offset=0, end_offset=1,
                     quote="x" * (MAX_QUOTE + 1))


def test_an_unknown_mark_is_refused_rather_than_stored():
    from app.api.v1.note_highlights import NewHighlight
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        NewHighlight(anchor="title", start_offset=0, end_offset=4, quote="word",
                     kind="neon")


def test_there_is_a_ceiling_on_how_many_one_note_can_hold():
    assert MAX_PER_NOTE == 200


# ---- no route exposes one student's reading to anyone else --------------------


def test_no_highlight_route_takes_a_user_id():
    # The absence is the feature: there must be no way to ask for *someone's*
    # highlights, only for your own.
    from app.main import app

    for path, methods in app.openapi()["paths"].items():
        if "highlight" not in path:
            continue
        assert "user_id" not in path and "student" not in path, path
        for operation in methods.values():
            names = {p.get("name") for p in operation.get("parameters") or []}
            assert not (names & {"user_id", "student_id"}), (path, names)


def test_an_element_with_no_text_in_it_cannot_be_highlighted():
    # anchor_targets lists `title` and `summary` for every note, empty or not,
    # because a lecture may still have something to say about them. A highlight is
    # a passage, so an element with no words is refused rather than marked.
    blank = SimpleNamespace(id=uuid4(), content={"title": "", "summary": "   ",
                                                 "sections": []})
    for anchor in ("title", "summary"):
        with pytest.raises(HTTPException) as caught:
            marks.checked_anchor(blank, anchor)
        assert caught.value.status_code == 422
