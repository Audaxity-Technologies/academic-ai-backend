"""Combined revision notes: one document for a whole course.

The thing a student actually wants the night before a paper, and the thing the app did
not have. These tests fix the two properties that make it trustworthy — it only ever
rearranges approved material, and it says where every item came from.
"""
from app.services.revision_service import build_revision, formula_key

LECTURE_ONE = ("Moment of inertia", {
    "title": "Moment of inertia",
    "summary": "Mass resists a push; I resists a twist.",
    "learning_objectives": ["Compute I for standard bodies"],
    "revision_summary": "I = sum m r^2, always about a stated axis.",
    "sections": [{
        "heading": "What it measures",
        "explanation": "Distance enters squared.",
        "formulas": ["I = \\sum m_i r_i^2", "I = \\tfrac{1}{2}MR^2"],
        "definitions": [{"term": "Radius of gyration", "definition": "I = Mk^2"}],
        "instructor_emphasis": ["Never write I without naming the axis."],
        "common_misconceptions": ["That a heavier body always has larger I."],
    }],
    "questions_and_answers": [
        {"question": "Why does a ring beat a disc?", "answer": "Mass sits further out."},
    ],
})

LECTURE_TWO = ("Rolling motion", {
    "title": "Rolling motion",
    "summary": "Rotation and translation at once.",
    "learning_objectives": ["Derive acceleration on an incline"],
    "sections": [{
        "heading": "Incline",
        "explanation": "Mass and radius cancel.",
        # The same disc result as lecture one, written differently. It must appear
        # once, citing both lectures.
        "formulas": ["I = \\frac{1}{2} M R^2", "a = \\frac{g\\sin\\theta}{1 + k}"],
        "definitions": [{"term": "Inertia factor", "definition": "k = I/MR^2"}],
        "instructor_emphasis": ["Mass and radius cancel; check your algebra."],
        "common_misconceptions": ["That the heavier body rolls down faster."],
    }],
    "questions_and_answers": [],
})

UNIT = [LECTURE_ONE, LECTURE_TWO]


# --- The formula sheet is the point ----------------------------------------------------

def test_formulas_from_every_lecture_land_on_one_sheet():
    document = build_revision(UNIT)
    shown = [item["text"] for item in document["formula_sheet"]]
    assert any("\\sum m_i r_i^2" in text for text in shown)
    assert any("g\\sin\\theta" in text for text in shown)


def test_the_same_formula_written_two_ways_appears_once():
    document = build_revision(UNIT)
    discs = [item for item in document["formula_sheet"]
             if formula_key(item["text"]) == formula_key("I = \\tfrac{1}{2}MR^2")]
    # One entry, not two, even though the LaTeX differs.
    assert len(discs) == 1
    # And it cites both lectures, which tells the student it was taught twice.
    assert len(discs[0]["sources"]) == 2
    assert discs[0]["repeated"] is True


def test_a_formula_is_shown_exactly_as_the_teacher_wrote_it():
    document = build_revision(UNIT)
    shown = [item["text"] for item in document["formula_sheet"]]
    # Normalisation is for comparing only. What appears is the original LaTeX, so it
    # renders the way it did in the lecture.
    assert "I = \\sum m_i r_i^2" in shown


def test_every_item_says_where_it_came_from():
    document = build_revision(UNIT)
    for group in ("formula_sheet", "definitions", "stressed_by_teacher",
                  "common_mistakes"):
        for item in document[group]:
            assert item["sources"], f"{group} item has no source: {item['text']}"
            assert any("Moment of inertia" in source or "Rolling motion" in source
                       for source in item["sources"])


# --- Teaching order, because lecture four assumes lecture one -------------------------

def test_the_outline_follows_teaching_order():
    document = build_revision(UNIT)
    assert [item["lecture"] for item in document["outline"]] == [
        "Moment of inertia", "Rolling motion"]


def test_the_teachers_own_summary_is_kept_where_there_is_one():
    document = build_revision(UNIT)
    first, second = document["outline"]
    assert first["revision_summary"] == "I = sum m r^2, always about a stated axis."
    # And absence is reported as absence, not as an empty string.
    assert second["revision_summary"] is None


# --- What the teacher stressed is separated from everything else ----------------------

def test_emphasis_and_misconceptions_are_collected_separately():
    document = build_revision(UNIT)
    stressed = [item["text"] for item in document["stressed_by_teacher"]]
    mistakes = [item["text"] for item in document["common_mistakes"]]
    assert "Never write I without naming the axis." in stressed
    assert "That the heavier body rolls down faster." in mistakes
    # They must not be mixed: one is what to do, the other is what not to do.
    assert not set(stressed) & set(mistakes)


def test_counts_describe_the_document_that_was_built():
    document = build_revision(UNIT)
    counts = document["counts"]
    assert counts["formulas"] == len(document["formula_sheet"])
    assert counts["mistakes"] == len(document["common_mistakes"])
    assert counts["questions"] == 1
    assert document["lectures"] == 2
    assert document["reading_minutes"] >= 1


# --- It must behave on material that is not tidy --------------------------------------

def test_a_course_with_no_notes_is_an_empty_document_not_an_error():
    document = build_revision([])
    assert document["lectures"] == 0
    assert document["formula_sheet"] == []
    assert document["counts"]["formulas"] == 0
    # Still a readable shape, so the page renders an honest "nothing yet".
    assert document["reading_minutes"] >= 1


def test_a_sparse_note_contributes_what_it_has():
    document = build_revision([("Thin lecture", {
        "title": "Thin", "summary": "Barely anything.",
        "sections": [{"heading": "Only prose", "explanation": "No formulas here."}],
    })])
    assert document["formula_sheet"] == []
    assert document["outline"][0]["headings"] == ["Only prose"]
    assert document["outline"][0]["summary"] == "Barely anything."


def test_malformed_sections_are_skipped_rather_than_crashing():
    # Notes are JSON written by a model and edited by people; a list of strings where
    # objects belong must not take the revision page down.
    document = build_revision([("Odd", {
        "title": "Odd", "summary": "s",
        "sections": ["not a section", None, {"heading": "Real", "explanation": "e",
                                             "formulas": ["E = mc^2"]}],
        "questions_and_answers": ["not a question", {"question": "q", "answer": "a"}],
    })])
    assert [item["text"] for item in document["formula_sheet"]] == ["E = mc^2"]
    assert document["outline"][0]["questions"] == [{"question": "q", "answer": "a"}]


def test_blank_and_whitespace_items_are_dropped():
    document = build_revision([("L", {
        "title": "L", "summary": "",
        "sections": [{"heading": "H", "explanation": "e",
                      "formulas": ["", "   ", "F = ma"],
                      "instructor_emphasis": ["  "]}],
    })])
    assert [item["text"] for item in document["formula_sheet"]] == ["F = ma"]
    assert document["stressed_by_teacher"] == []
    assert document["outline"][0]["summary"] is None


def test_typography_does_not_duplicate_an_emphasis_point():
    # The same sentence typed with a curly apostrophe in one lecture and a straight
    # one in another is one point, not two.
    curly = "Don’t drop the sign."
    straight = "Don't drop the sign."
    document = build_revision([
        ("One", {"title": "a", "summary": "s", "sections": [
            {"heading": "h", "explanation": "e", "instructor_emphasis": [curly]}]}),
        ("Two", {"title": "b", "summary": "s", "sections": [
            {"heading": "h", "explanation": "e", "instructor_emphasis": [straight]}]}),
    ])
    assert len(document["stressed_by_teacher"]) == 1
    assert document["stressed_by_teacher"][0]["sources"] == ["One — h", "Two — h"]


def test_a_definition_keeps_its_explanation():
    document = build_revision(UNIT)
    gyration = next(item for item in document["definitions"]
                    if item["text"] == "Radius of gyration")
    assert gyration["detail"] == "I = Mk^2"


def test_student_view_asks_for_approved_notes_only(monkeypatch):
    """A teacher previewing as a student used to see drafts counted in the sheet."""
    from datetime import datetime
    from types import SimpleNamespace
    from unittest.mock import Mock
    from uuid import uuid4

    from app.api.v1 import revision as route
    from app.core.constants import NoteStatus, UserRole

    course = SimpleNamespace(id=uuid4(), code="CS201", name="Data Structures")
    notes = [SimpleNamespace(title="Approved lecture", content={"title": "A"},
                             status=NoteStatus.APPROVED, created_at=datetime(2026, 12, 1)),
             SimpleNamespace(title="Draft lecture", content={"title": "D"},
                             status=NoteStatus.DRAFT, created_at=datetime(2026, 12, 2))]
    monkeypatch.setattr(route, "CourseService", lambda db: SimpleNamespace(
        get_course_for_user=lambda course_id, user: course))
    monkeypatch.setattr(route, "NoteService", lambda db: SimpleNamespace(
        get_course_notes=lambda course_id: notes))
    seen = []
    monkeypatch.setattr(route, "build_revision", lambda items: seen.append(
        [title for title, _ in items]) or {})
    teacher = SimpleNamespace(id=uuid4(), role=UserRole.TEACHER)

    route.course_revision(course.id, approved_only=False, db=Mock(), user=teacher)
    preview = route.course_revision(course.id, approved_only=True, db=Mock(), user=teacher)

    assert seen == [["Approved lecture", "Draft lecture"], ["Approved lecture"]]
    assert "1 lecture note(s) are not approved yet" in preview["note"]
