"""The notes for a module, as one printable document.

The properties worth pinning: the document covers exactly what the spoken
lecture would cover, a class with no notes is named rather than dropped, and a
teacher's punctuation cannot escape into a download header.
"""
from types import SimpleNamespace
from uuid import uuid4

import pytest
# PyMuPDF is already a dependency of this project; no new one is added to
# read back what was written.
import pymupdf

from app.ai.export.module_pdf import generate_module_pdf, _has_content
from app.api.v1.module_export import safe_filename


def written(tmp_path, classes, **over):
    target = tmp_path / "out.pdf"
    generate_module_pdf(over.pop("title", "Algorithms"), classes, str(target), **over)
    document = pymupdf.open(str(target))
    return document, "\n".join(page.get_text() for page in document)


NOTE = {
    "summary": "Greedy choices are locally optimal.",
    "learning_objectives": ["Recognise the exchange argument"],
    "sections": [{"heading": "Exchange argument", "explanation": "Swap and compare."}],
    "questions_and_answers": [{"question": "When does it fail?", "answer": "Knapsack."}],
    "revision_summary": "Local choices, global proof.",
}


# ---- every class the caller passed is in the document -------------------------


def test_each_class_appears_under_its_own_numbered_heading(tmp_path):
    document, text = written(tmp_path, [
        {"title": "Greedy techniques", "content": NOTE},
        {"title": "Dynamic programming", "content": NOTE},
    ])
    assert "Class 1" in text and "Greedy techniques" in text
    assert "Class 2" in text and "Dynamic programming" in text


def test_the_contents_page_lists_every_class(tmp_path):
    document, text = written(tmp_path, [
        {"title": "First class", "content": NOTE},
        {"title": "Second class", "content": NOTE},
        {"title": "Third class", "content": NOTE},
    ])
    assert "Contents" in text
    for title in ("First class", "Second class", "Third class"):
        assert title in text


def test_each_class_starts_on_a_fresh_page(tmp_path):
    # Cover, contents, then one page at minimum per class.
    document, _ = written(tmp_path, [
        {"title": f"Class {n}", "content": NOTE} for n in range(1, 5)
    ])
    assert document.page_count >= 6


def test_the_notes_themselves_are_rendered_not_just_the_titles(tmp_path):
    _, text = written(tmp_path, [{"title": "Greedy", "content": NOTE}])
    assert "Greedy choices are locally optimal" in text
    assert "Exchange argument" in text
    assert "Knapsack" in text
    assert "Local choices, global proof" in text


# ---- a class with no notes is named, never dropped ----------------------------


def test_a_class_with_no_notes_is_still_listed_and_marked(tmp_path):
    # Dropping it would give a student a document that silently skips a class.
    # Only naming it tells them to go and ask.
    _, text = written(tmp_path, [
        {"title": "Taught and written up", "content": NOTE},
        {"title": "Taught but not written up", "content": {}},
    ])
    assert "Taught but not written up" in text
    assert "no notes yet" in text
    assert "not been written yet" in text


def test_an_empty_class_does_not_renumber_the_ones_after_it(tmp_path):
    _, text = written(tmp_path, [
        {"title": "Alpha", "content": NOTE},
        {"title": "Beta", "content": {}},
        {"title": "Gamma", "content": NOTE},
    ])
    assert "Class 3" in text and "Gamma" in text


@pytest.mark.parametrize("content,expected", [
    ({"summary": "something"}, True),
    ({"sections": [{"heading": "h"}]}, True),
    ({"revision_summary": "r"}, True),
    ({"questions_and_answers": [{"question": "q"}]}, True),
    ({"learning_objectives": ["o"]}, True),
    ({}, False),
    ({"summary": "", "sections": []}, False),
    ({"title": "A title and nothing else"}, False),
    (None, False),
    ("not a dict", False),
])
def test_what_counts_as_having_notes(content, expected):
    assert _has_content(content) is expected


# ---- text from a teacher cannot break the document ----------------------------


def test_angle_brackets_in_a_note_print_rather_than_becoming_markup(tmp_path):
    # reportlab's <b> and <i> are added after escaping, so a note about
    # comparing a < b renders the characters instead of opening a tag.
    _, text = written(tmp_path, [{
        "title": "Comparisons",
        "content": {"summary": "If a < b and b > c then <b>swap</b> them."},
    }])
    assert "a < b" in text
    assert "<b>swap</b>" in text


def test_characters_the_builtin_fonts_cannot_draw_are_mapped(tmp_path):
    # Generated notes are full of these; untouched they print as black boxes.
    _, text = written(tmp_path, [{
        "title": "Bounds",
        "content": {"summary": "n ≤ m, so f(n) → 0 and x ≠ y."},
    }])
    assert "<=" in text and "->" in text and "!=" in text
    assert "≤" not in text and "→" not in text


def test_a_title_with_no_text_at_all_still_names_the_class(tmp_path):
    _, text = written(tmp_path, [{"title": "", "content": NOTE}])
    assert "Untitled class" in text


# ---- the download's filename --------------------------------------------------


def test_a_filename_cannot_carry_quotes_or_newlines_into_the_header():
    # This value goes into Content-Disposition; a stray quote or newline is how
    # a download gets a name nobody intended.
    name = safe_filename('Algo: "Greedy"/D&C\r\nX')
    assert name.endswith(".pdf")
    for forbidden in ('"', "\r", "\n", "/", "\\", ":", "&"):
        assert forbidden not in name


def test_a_filename_is_never_empty():
    for title in ("", "   ", "///", "...", None):
        assert safe_filename(title) == "notes.pdf"


def test_a_very_long_title_is_cut_to_something_a_filesystem_accepts():
    name = safe_filename("Dynamic Programming " * 40)
    assert len(name) <= 84


def test_an_ordinary_title_is_left_readable():
    assert safe_filename("Design and Analysis of Algorithms - One module") == (
        "Design and Analysis of Algorithms - One module.pdf")


# ---- the document and the spoken lecture agree on scope ------------------------


def test_the_export_offers_exactly_the_lecture_scopes():
    # If these drifted, a student could get a PDF of material the spoken
    # lecture refuses to cover.
    from app.services import course_lecture_service as lecture
    import app.api.v1.module_export as export

    assert export.course_lecture.SCOPES == lecture.SCOPES


def test_the_export_resolves_its_classes_with_the_lecture_s_own_function():
    import app.api.v1.module_export as export
    from app.services import course_lecture_service as lecture

    assert export.course_lecture.resolve_sources is lecture.resolve_sources


def test_the_route_is_registered_and_takes_a_scope():
    from app.main import app

    path = "/api/v1/notes/{note_id}/module-notes.pdf"
    operation = app.openapi()["paths"][path]["get"]
    names = {p["name"] for p in operation["parameters"]}
    assert "scope" in names and "note_id" in names
