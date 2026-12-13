"""The live tutor's briefing, limits and refusals.

The conversation itself is a socket to Google and is verified by holding one
(see `docs/VOICE_LATENCY.md`). What is worth pinning here is everything around
it: that a student is briefed on approved material only, that the briefing is
bounded rather than silently enormous, and that the socket refuses without
saying which reason it refused for.
"""
import os
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

if os.getenv("AUDAXITY_DATABASE_INTEGRATION") != "1":
    os.environ.setdefault("DATABASE_URL",
                          "postgresql+psycopg://test:test@localhost/audaxity_test_unused")
os.environ["JWT_SECRET_KEY"] = "audaxity-test-only-not-a-real-secret"

import pytest

from app.services import tutor_live
from app.services.tutor_live import (
    BRIEFING_BUDGET, AlreadyTalking, build_briefing, claim_session,
    release_session, system_instruction,
)


def _note(title, summary="", sections=(), status="approved"):
    return SimpleNamespace(
        title=title,
        status=status,
        content={"summary": summary,
                 "sections": [{"heading": h, "body": b} for h, b in sections]},
    )


def _db(rows):
    db = Mock()
    db.execute.return_value.all.return_value = rows
    return db


def test_the_briefing_is_the_teachers_notes_in_teaching_order():
    rows = [(_note("Moment of inertia", "Mass resists a push."), "class 1"),
            (_note("Torque", "", [("Definition", "Force times distance.")]), "class 2")]

    briefing = build_briefing(_db(rows), uuid4(), SimpleNamespace(id=uuid4()))

    assert briefing.lectures == 2
    assert "Moment of inertia" in briefing.text
    assert "Force times distance." in briefing.text
    assert briefing.text.index("Moment of inertia") < briefing.text.index("Torque")
    assert not briefing.truncated


def test_a_note_with_no_body_is_not_counted_as_a_lecture():
    """An empty note would otherwise inflate "briefed on 4 classes" to a lie."""
    rows = [(_note("Empty"), "class 1"),
            (_note("Real", "Something to say."), "class 2")]

    briefing = build_briefing(_db(rows), uuid4(), SimpleNamespace(id=uuid4()))

    assert briefing.lectures == 1


def test_an_oversized_course_is_truncated_and_says_so():
    """Silently dropping half a course would make the tutor confidently wrong."""
    big = [(_note(f"Class {i}", "x" * 4000), f"c{i}") for i in range(20)]

    briefing = build_briefing(_db(big), uuid4(), SimpleNamespace(id=uuid4()))

    assert briefing.truncated is True
    assert len(briefing.text) <= BRIEFING_BUDGET
    assert briefing.lectures < 20


def test_a_course_with_nothing_approved_is_empty_not_a_blank_briefing():
    briefing = build_briefing(_db([]), uuid4(), SimpleNamespace(id=uuid4()))
    assert briefing.empty


def test_the_instruction_keeps_the_tutor_inside_the_course():
    """The product's whole claim: it answers from this teacher's notes."""
    briefing = build_briefing(
        _db([(_note("Torque", "Turning effect."), "c1")]),
        uuid4(), SimpleNamespace(id=uuid4()))

    instruction = system_instruction(briefing)

    assert "Turning effect." in instruction
    assert "never fill a gap" in instruction.lower()
    # It is being spoken, so it must not be told to write markdown.
    assert "no markdown" in instruction.lower()


# -- one conversation at a time --------------------------------------------


def test_a_second_session_for_the_same_person_is_refused():
    user_id = uuid4()
    key = claim_session(user_id)
    try:
        with pytest.raises(AlreadyTalking):
            claim_session(user_id)
    finally:
        release_session(key)


def test_releasing_lets_them_start_again():
    user_id = uuid4()
    release_session(claim_session(user_id))
    release_session(claim_session(user_id))


def test_two_people_can_talk_at_once():
    first, second = claim_session(uuid4()), claim_session(uuid4())
    release_session(first)
    release_session(second)


def test_a_session_has_a_ceiling():
    """A forgotten tab is a meter running, so the ceiling is not optional."""
    assert 0 < tutor_live.MAX_SESSION_SECONDS <= 30 * 60
    assert 0 < tutor_live.IDLE_SECONDS < tutor_live.MAX_SESSION_SECONDS
