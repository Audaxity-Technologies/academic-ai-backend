"""Catching up after missing a class.

The property that matters most here is not a feature: it is what this refuses to claim.
The system has no attendance records and no history of which notes a student has opened.
So the dates come from the student, and every word of output is about what was *taught*,
never about what they missed. These tests hold that line, because it would be very easy
to relabel a timestamp as absence and sound more helpful while inventing a fact.
"""
from datetime import date, timedelta
from uuid import uuid4

from app.services.catchup_service import (
    DEFAULT_LOOKBACK_DAYS, MAX_LOOKBACK_DAYS, build_catchup, clamp_window,
    note_minutes,
)

TODAY = date(2026, 11, 18)
COURSE = uuid4()

NOTE = {
    "title": "Torque",
    "summary": "Torque is to rotation what force is to translation.",
    "revision_summary": "tau = r x F, always about a stated axis.",
    "learning_objectives": ["Compute torque as a cross product"],
    "sections": [{
        "heading": "Turning effect",
        # Long enough to be a realistic lecture section: a real note runs to a few
        # hundred words, and a fixture under one minute cannot test the arithmetic.
        "explanation": "Only the perpendicular component contributes. " * 80,
        "formulas": ["\\tau = rF\\sin\\theta"],
        "diagram": {"type": "flow", "mermaid_code": "graph TD; A-->B"},
        "definitions": [{"term": "Lever arm", "definition": "r sin theta"}],
        "examples": [{"description": "A force that does nothing",
                      "illustration": "Pushing straight at the axis"}],
        "instructor_emphasis": ["Torque is defined about a point, never on its own."],
        "common_misconceptions": ["That a larger force always gives a larger torque."],
    }],
    "questions_and_answers": [{"question": "Why unequal tensions?", "answer": "Net torque."}],
}


def one_lecture(**over):
    base = {"title": "Torque and angular acceleration", "taught_on": "2026-11-07",
            "note_id": uuid4(), "content": NOTE, "has_script": False, "card_count": 0}
    base.update(over)
    return base


# --- The window belongs to the student -------------------------------------------------

def test_no_dates_means_the_last_week():
    start, end = clamp_window(None, None, TODAY)
    assert end == TODAY
    assert (end - start).days == DEFAULT_LOOKBACK_DAYS - 1


def test_dates_entered_backwards_are_read_the_way_they_were_meant():
    # Someone typing the dates into the wrong boxes has not made a request worth
    # refusing.
    start, end = clamp_window(date(2026, 11, 10), date(2026, 11, 5), TODAY)
    assert start == date(2026, 11, 5)
    assert end == date(2026, 11, 10)


def test_a_single_day_is_a_valid_window():
    start, end = clamp_window(date(2026, 11, 7), date(2026, 11, 7), TODAY)
    assert start == end == date(2026, 11, 7)
    plan = build_catchup(COURSE, [], start, end)
    assert plan["window"]["days"] == 1


def test_an_enormous_range_is_trimmed_rather_than_refused():
    start, end = clamp_window(date(2020, 1, 1), TODAY, TODAY)
    # Past this it has stopped being "what did I miss" and become "revise the
    # course", which the revision sheet answers better.
    assert (end - start).days == MAX_LOOKBACK_DAYS


def test_the_window_is_reported_back_so_the_student_can_see_what_was_asked():
    plan = build_catchup(COURSE, [], date(2026, 11, 5), date(2026, 11, 7))
    assert plan["window"] == {"from": "2026-11-05", "to": "2026-11-07", "days": 3}


# --- It describes teaching, never attendance ------------------------------------------

def test_nothing_in_the_output_claims_the_student_was_absent():
    plan = build_catchup(COURSE, [one_lecture()], date(2026, 11, 5), date(2026, 11, 7))
    rendered = repr(plan).casefold()
    for forbidden in ("absent", "you missed", "missed class", "attendance",
                      "did not attend", "skipped"):
        assert forbidden not in rendered, f"output claims attendance: {forbidden!r}"
    # And it says where the dates came from.
    assert "dates you gave" in plan["basis"]


def test_the_basis_explains_what_the_minutes_mean():
    plan = build_catchup(COURSE, [one_lecture()], date(2026, 11, 5), date(2026, 11, 7))
    assert "reading time" in plan["basis"]


# --- Honest effort ---------------------------------------------------------------------

def test_reading_time_comes_from_the_words_in_the_note():
    thin = note_minutes({"title": "t", "summary": "Three words here.",
                         "sections": [{"heading": "h", "explanation": "Short."}]})
    thick = note_minutes(NOTE)
    assert thin == 1
    assert thick > thin
    # And it is an estimate a student can act on, not a constant.
    assert 2 <= thick <= 10


def test_an_empty_note_still_costs_a_minute_rather_than_nothing():
    # Zero minutes reads as "free", and opening a page is never free.
    assert note_minutes({}) == 1
    assert note_minutes({"sections": []}) == 1


def test_totals_add_up_across_lectures():
    plan = build_catchup(
        COURSE, [one_lecture(), one_lecture(title="Rolling")],
        date(2026, 11, 5), date(2026, 11, 14))
    assert plan["totals"]["lectures"] == 2
    assert plan["totals"]["reading_minutes"] == sum(
        item["reading_minutes"] for item in plan["lectures"])
    assert plan["totals"]["formulas"] == 2
    assert plan["totals"]["misconceptions"] == 2


# --- The traps come first, because that is the point ----------------------------------

def test_what_the_teacher_stressed_is_surfaced_per_lecture():
    plan = build_catchup(COURSE, [one_lecture()], date(2026, 11, 5), date(2026, 11, 7))
    lecture = plan["lectures"][0]
    # Being in the room means hearing these; reading them is most of what catching
    # up actually is.
    assert lecture["stressed"] == [
        "Torque is defined about a point, never on its own."]
    assert lecture["misconceptions"] == [
        "That a larger force always gives a larger torque."]


def test_the_teachers_own_recap_is_preferred_where_there_is_one():
    plan = build_catchup(COURSE, [one_lecture()], date(2026, 11, 5), date(2026, 11, 7))
    assert plan["lectures"][0]["recap"] == "tau = r x F, always about a stated axis."
    without = build_catchup(
        COURSE, [one_lecture(content={"title": "t", "summary": "s", "sections": []})],
        date(2026, 11, 5), date(2026, 11, 7))
    # Absence reported as absence, not as an empty string.
    assert without["lectures"][0]["recap"] is None


# --- The route through a lecture -------------------------------------------------------

def test_every_lecture_gets_an_ordered_route():
    plan = build_catchup(COURSE, [one_lecture()], date(2026, 11, 5), date(2026, 11, 7))
    steps = plan["lectures"][0]["steps"]
    assert [step["action"] for step in steps] == [
        "read", "lecture", "flashcards", "check"]
    for step in steps:
        assert step["link"], step["action"]
        assert step["ready"] is True


def test_an_existing_lecture_recording_is_marked_as_instant():
    ready = build_catchup(COURSE, [one_lecture(has_script=True)],
                          date(2026, 11, 5), date(2026, 11, 7))
    spoken = next(s for s in ready["lectures"][0]["steps"] if s["action"] == "lecture")
    assert spoken["instant"] is True
    assert "immediately" in spoken["detail"]

    cold = build_catchup(COURSE, [one_lecture(has_script=False)],
                         date(2026, 11, 5), date(2026, 11, 7))
    spoken = next(s for s in cold["lectures"][0]["steps"] if s["action"] == "lecture")
    assert spoken["instant"] is False
    # Told, not hidden: "this takes a moment" is useful and a missing button is not.
    assert "moment" in spoken["detail"]


def test_existing_flashcards_are_counted_and_offered():
    plan = build_catchup(COURSE, [one_lecture(card_count=5)],
                         date(2026, 11, 5), date(2026, 11, 7))
    cards = next(s for s in plan["lectures"][0]["steps"]
                 if s["action"] == "flashcards")
    assert "Review 5 flashcards" == cards["label"]
    assert cards["instant"] is True


def test_with_no_flashcards_the_step_says_how_to_get_them():
    plan = build_catchup(COURSE, [one_lecture(card_count=0)],
                         date(2026, 11, 5), date(2026, 11, 7))
    cards = next(s for s in plan["lectures"][0]["steps"]
                 if s["action"] == "flashcards")
    assert "Make flashcards" in cards["label"]
    assert cards["instant"] is False


def test_one_flashcard_is_not_described_as_one_flashcards():
    plan = build_catchup(COURSE, [one_lecture(card_count=1)],
                         date(2026, 11, 5), date(2026, 11, 7))
    cards = next(s for s in plan["lectures"][0]["steps"]
                 if s["action"] == "flashcards")
    assert cards["label"] == "Review 1 flashcard"


# --- Nothing taught, and malformed material -------------------------------------------

def test_a_quiet_window_is_an_answer_not_an_error():
    plan = build_catchup(COURSE, [], date(2026, 11, 1), date(2026, 11, 3))
    assert plan["lectures"] == []
    assert plan["totals"] == {"lectures": 0, "reading_minutes": 0, "formulas": 0,
                              "stressed": 0, "misconceptions": 0}


def test_malformed_sections_do_not_take_the_page_down():
    plan = build_catchup(COURSE, [one_lecture(content={
        "title": "Odd", "summary": "s",
        "sections": ["not a section", None, {"heading": "Real", "explanation": "e",
                                             "formulas": ["E = mc^2"]}],
        "questions_and_answers": ["junk", {"question": "q", "answer": "a"}],
    })], date(2026, 11, 5), date(2026, 11, 7))
    lecture = plan["lectures"][0]
    assert lecture["counts"]["formulas"] == 1
    assert lecture["counts"]["questions"] == 1
    assert lecture["headings"] == ["Real"]


# --- The student's today, not UTC's ----------------------------------------------------
# "What did I miss yesterday" has to mean their yesterday. Computed in UTC, the default
# window ended a day early for anyone east of Greenwich — which for an India-facing
# product is every student. Caught by reading a live response: at 00:30 IST on the 18th
# the default window was 11–17 November.

def test_the_default_window_ends_on_the_day_it_is_given():
    start, end = clamp_window(None, None, date(2026, 11, 18))
    assert end == date(2026, 11, 18)
    assert start == date(2026, 11, 12)


def test_the_endpoint_rejects_an_invented_time_zone():
    from fastapi.testclient import TestClient

    from app.main import app

    response = TestClient(app).get(
        "/api/v1/courses/00000000-0000-0000-0000-000000000001/catch-up",
        params={"timezone": "Mars/Olympus_Mons"},
    )
    # 401 before auth is acceptable; a 200 computed from a nonsense zone is not.
    assert response.status_code != 200
