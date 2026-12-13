"""A real syllabus must be confirmable as the parser reads it.

BCSE204L prints module 8 as "Contemporary Issues, 2 hours" with nothing listed
under it — a guest-lecture slot. The parser read that correctly and reported
it, and then confirmation refused the document: "Every unit must have at least
one topic." A teacher uploading their own official syllabus was stopped, and
had to invent a topic for a module that deliberately has none.
"""
import os
from types import SimpleNamespace
from unittest.mock import Mock

if os.getenv("AUDAXITY_DATABASE_INTEGRATION") != "1":
    os.environ.setdefault("DATABASE_URL",
                          "postgresql+psycopg://test:test@localhost/audaxity_test_unused")
os.environ["JWT_SECRET_KEY"] = "audaxity-test-only-not-a-real-secret"

import pytest

from app.services.syllabus_document_service import SyllabusDocumentService


def _unit(title, topics, hours=None):
    return {"title": title, "number": None, "description": None, "pages": [],
            "hours": hours,
            "topics": [{"title": t, "description": None, "pages": [],
                        "hours": None, "subtopics": []} for t in topics]}


def _document(units):
    return SimpleNamespace(
        parsing_status="completed",
        parsing_report={"pages_processed": 3, "warnings": [], "needs_review": False},
        hierarchy={"subject_name": "Design and Analysis of Algorithms",
                   "course_code": "BCSE204L", "references": [],
                   "learning_outcomes": [], "assessment": [],
                   "units": units, "needs_review": False, "review_reason": None})


def test_a_module_the_syllabus_leaves_open_can_still_be_confirmed():
    """The defect itself, in the shape the real document has."""
    document = _document([
        _unit("String Matching Algorithms", ["KMP algorithm", "Rabin-Karp"]),
        _unit("Contemporary Issues", [], hours=2),
    ])

    hierarchy = SyllabusDocumentService(Mock()).checked_hierarchy(document)

    assert [unit.title for unit in hierarchy.units] == [
        "String Matching Algorithms", "Contemporary Issues"]
    # The empty module is kept as it is, not filled in with an invented topic.
    assert hierarchy.units[1].topics == []


def test_a_syllabus_with_no_topics_at_all_is_still_refused():
    """Nothing to teach against is a different thing from one open module."""
    document = _document([_unit("Contemporary Issues", [])])

    with pytest.raises(ValueError) as refused:
        SyllabusDocumentService(Mock()).checked_hierarchy(document)

    assert "no topics to teach against" in str(refused.value)


def test_an_unparsed_document_is_refused():
    document = _document([_unit("Unit I", ["A topic"])])
    document.parsing_status = "pending"

    with pytest.raises(ValueError) as refused:
        SyllabusDocumentService(Mock()).checked_hierarchy(document)

    assert "Parse" in str(refused.value)
