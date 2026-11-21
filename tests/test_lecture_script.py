"""A lecture teaches from the notes. It never reads them back, and never points at air."""
from types import SimpleNamespace
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.schemas.lecture_script import GeneratedLectureScript
from app.services import lecture_script_service as lectures
from app.services.lecture_script_service import (
    anchor_targets, echoes_source, estimate_seconds, is_stale, note_outline,
    validate_script,
)

NOTE = {
    "title": "Normalisation",
    "summary": "Splitting tables so a fact is stored once.",
    "learning_objectives": ["Explain third normal form", "Spot a transitive dependency"],
    "sections": [
        {
            "heading": "Third normal form",
            "explanation": "A table is in third normal form when no non-key attribute "
                           "depends on another non-key attribute.",
            "formulas": ["X -> Y, Y -> Z implies X -> Z"],
            "diagram": {"type": "flow", "mermaid_code": "graph TD; Order-->Customer"},
            "definitions": [{"term": "Transitive dependency",
                             "definition": "A depends on B which depends on C"}],
            "examples": [{"description": "An orders table",
                          "illustration": "Move the city out to its own table"}],
            "instructor_emphasis": ["This is where marks are lost in the exam"],
            "common_misconceptions": ["Second normal form implies third"],
        },
    ],
    "questions_and_answers": [{"question": "What is 3NF?",
                               "answer": "No transitive dependencies"}],
    "revision_summary": "One fact, one place.",
}


def beat(anchor, speech, action="focus", intent="explain", pause=0.0):
    return {"anchor": anchor, "action": action, "intent": intent, "speech": speech,
            "emphasis": [], "pause_after": pause}


def script_with(beats, anchor="section:0"):
    return GeneratedLectureScript.model_validate({
        "opening": "Right, let us look at what normalisation is actually for.",
        "chapters": [{"title": "Third normal form", "anchor": anchor, "beats": beats}],
        "closing": "Try the practice questions on this before the week is out.",
    })


# --- Anchors are the contract between generator, validator and page -------------------

def test_every_element_of_a_note_has_an_anchor():
    targets = anchor_targets(NOTE)
    assert set(targets) == {
        "title", "summary", "objective:0", "objective:1", "section:0",
        "section:0.formula:0", "section:0.diagram", "section:0.definition:0",
        "section:0.example:0", "section:0.emphasis:0", "section:0.misconception:0",
        "qa:0", "revision",
    }
    # Each anchor points at the text it is about, which is what lets the validator
    # tell teaching from reading.
    # The section anchor carries its heading and explanation; "transitive" lives in
    # the definition, which has an anchor of its own.
    assert "non-key attribute" in targets["section:0"].lower()
    assert "transitive" in targets["section:0.definition:0"].lower()
    assert targets["section:0.diagram"].startswith("graph TD")


def test_an_absent_diagram_gets_no_anchor():
    without = {**NOTE, "sections": [{**NOTE["sections"][0], "diagram": {"type": "none",
                                                                        "mermaid_code": None}}]}
    assert "section:0.diagram" not in anchor_targets(without)


def test_a_malformed_note_yields_no_anchors_rather_than_raising():
    assert anchor_targets(None) == {}
    assert anchor_targets({"sections": ["not a section"]})["title"] == ""


def test_a_beat_pointing_at_nothing_is_refused():
    with pytest.raises(ValueError) as refused:
        validate_script(script_with([beat("section:7", "Look at the seventh section.")]),
                        NOTE)
    assert "not in these notes" in str(refused.value)

    with pytest.raises(ValueError):
        validate_script(script_with([beat("section:0.formula:3", "Look here.")]), NOTE)


def test_a_chapter_pointing_at_nothing_is_refused():
    with pytest.raises(ValueError):
        validate_script(script_with([beat("section:0", "A fair point.")],
                                     anchor="section:9"), NOTE)


def test_a_valid_script_passes():
    validate_script(script_with([
        beat("section:0", "The rule here is simpler than it sounds: nothing that is "
                          "not a key should depend on anything else that is not a key."),
        beat("section:0.diagram", "Watch what happens to the arrows when I split this.",
             action="reveal"),
        beat("section:0.misconception:0", "People assume the second rule gives you the "
                                          "third for free. It does not.", intent="warn"),
    ]), NOTE)


# --- A lecture must not be the page read aloud ----------------------------------------

def test_reading_the_page_back_is_detected():
    on_page = NOTE["sections"][0]["explanation"]
    # Near-verbatim: this is the failure the whole feature exists to avoid.
    assert echoes_source(on_page, on_page) is True
    assert echoes_source(
        "A table is in third normal form when no non-key attribute depends on "
        "another non-key attribute.", on_page) is True


def test_teaching_about_the_page_is_not_reading_it():
    on_page = NOTE["sections"][0]["explanation"]
    assert echoes_source(
        "Ask yourself one question about every column: does this need the whole key, "
        "or does it really belong to something else in the row?", on_page) is False


def test_a_short_line_is_never_judged_an_echo():
    # Reading a formula or a term aloud is fair and too short to measure.
    assert echoes_source("Third normal form.", NOTE["sections"][0]["explanation"]) is False


def test_a_script_that_mostly_reads_the_notes_is_refused():
    on_page = NOTE["sections"][0]["explanation"]
    with pytest.raises(ValueError) as refused:
        validate_script(script_with([
            beat("section:0", on_page),
            beat("section:0", "A table is in third normal form when no non-key "
                              "attribute depends on another non-key attribute at all."),
        ]), NOTE)
    assert "reads the notes" in str(refused.value)


def test_one_close_beat_among_several_is_tolerated():
    on_page = NOTE["sections"][0]["explanation"]
    validate_script(script_with([
        beat("section:0", on_page),
        beat("section:0.formula:0", "Follow the arrows: the first gets you to the "
                                    "middle, the middle gets you to the end, so the "
                                    "first reaches the end without asking the key."),
        beat("section:0.example:0", "Here is the version everybody writes first, and "
                                    "the one change that fixes it."),
    ]), NOTE)


def test_an_empty_script_cannot_be_stored():
    with pytest.raises(ValidationError):
        script_with([])


# --- What the generator is told --------------------------------------------------------

def test_the_outline_hands_over_emphasis_and_misconceptions():
    outline = note_outline(NOTE)
    assert len(outline) == 1
    section = outline[0]
    # The two most valuable lines in a note for a lecture: what the teacher stressed,
    # and what students get wrong.
    assert section["emphasis"] == [{
        "anchor": "section:0.emphasis:0",
        "text": "This is where marks are lost in the exam",
    }]
    assert section["misconceptions"][0]["anchor"] == "section:0.misconception:0"
    assert section["has_diagram"] is True
    assert section["diagram_anchor"] == "section:0.diagram"
    assert section["formulas"][0]["anchor"] == "section:0.formula:0"


def test_the_prompt_forbids_reading_and_names_only_real_anchors():
    prompt = lectures.build_prompt(NOTE, "exam_oriented")
    assert "Do NOT read the page" in prompt
    assert "Never invent one" in prompt
    assert "section:0.diagram" in prompt
    assert "marks are lost" in prompt
    # The emphasis the prompt tells the model to build beats from is pointable.
    assert "section:0.emphasis:0" in prompt
    # The style actually reaches the model.
    assert "sitting an exam" in prompt


def test_an_unknown_style_falls_back_rather_than_failing():
    prompt = lectures.build_prompt(NOTE, "interpretive_dance")
    assert lectures.STYLES["detailed"] in prompt


# --- Length and staleness --------------------------------------------------------------

def test_length_is_estimated_from_words_and_pauses():
    short = script_with([beat("section:0", "One short line about this.")])
    # Kept under the schema's own 1200-character cap on a single beat.
    long = script_with([beat("section:0", " ".join(["word"] * 200), pause=3.0)])
    assert estimate_seconds(short) < estimate_seconds(long)
    # 200 words at the stated 150 words a minute is about 80 seconds.
    assert 75 <= estimate_seconds(long) <= 95
    # The pause is counted, not just the words.
    without_pause = script_with([beat("section:0", " ".join(["word"] * 200))])
    assert estimate_seconds(long) - estimate_seconds(without_pause) == 3


def test_a_note_edited_after_the_lecture_is_stale():
    written = datetime(2026, 11, 17, 9, 0, tzinfo=UTC)
    script = SimpleNamespace(note_revision=written)
    assert is_stale(script, SimpleNamespace(updated_at=written)) is False
    # A second of slack, because the stamp comes from the note's own row.
    assert is_stale(script, SimpleNamespace(
        updated_at=written + timedelta(milliseconds=500))) is False
    assert is_stale(script, SimpleNamespace(
        updated_at=written + timedelta(minutes=5))) is True
    # A naive timestamp is compared, not crashed on.
    assert is_stale(SimpleNamespace(note_revision=written.replace(tzinfo=None)),
                    SimpleNamespace(updated_at=written + timedelta(hours=1))) is True


def test_notes_with_no_sections_cannot_be_lectured(monkeypatch):
    note = SimpleNamespace(id=uuid4(), content={"title": "Empty", "sections": []},
                           updated_at=datetime.now(UTC))
    with pytest.raises(HTTPException) as refused:
        lectures.generate_script(Mock(), note, "detailed")
    assert refused.value.status_code == 422


def test_a_provider_failure_stores_nothing(monkeypatch):
    note = SimpleNamespace(id=uuid4(), content=NOTE, updated_at=datetime.now(UTC))
    db = Mock()
    monkeypatch.setattr(lectures.llm_client, "generate_content",
                        lambda **_: (_ for _ in ()).throw(RuntimeError("provider down")))
    with pytest.raises(HTTPException) as refused:
        lectures.generate_script(db, note, "detailed")
    assert refused.value.status_code == 502
    db.add.assert_not_called()
    db.commit.assert_not_called()
    db.rollback.assert_called_once()


def test_a_script_that_fails_validation_stores_nothing(monkeypatch):
    note = SimpleNamespace(id=uuid4(), content=NOTE, updated_at=datetime.now(UTC))
    db = Mock()
    monkeypatch.setattr(lectures.llm_client, "generate_content", lambda **_: {
        "opening": "Here we go.",
        "chapters": [{"title": "Nowhere", "anchor": "section:0",
                      "beats": [beat("section:4", "Look at the fifth section.")]}],
        "closing": None,
    })
    with pytest.raises(HTTPException) as refused:
        lectures.generate_script(db, note, "detailed")
    # A beat pointing at nothing would scroll the reader to nothing, so the whole
    # script is refused rather than half-stored.
    assert refused.value.status_code == 502
    db.add.assert_not_called()
    db.commit.assert_not_called()
