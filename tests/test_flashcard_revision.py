"""Decks organise; they never reschedule. Streaks are counted, never encouraged."""
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.schemas.flashcard import FileCards, ReviewRequest
from app.services.flashcard_revision import (
    AGAIN, CARD_STATES, EASY, GOOD, GRADE_RATINGS, GRADES, HARD, LEARNING, MATURE,
    NEW, RELEARNING, YOUNG, card_state, describe_card, grade_for, preview_schedule,
    queue_summary, rating_for, review_days, state_counts, streak,
)
from app.services.flashcard_service import sm2

NOW = datetime(2026, 11, 12, 9, 0, tzinfo=UTC)
UTC_ZONE = ZoneInfo("UTC")


def card(**values):
    defaults = {"id": uuid4(), "review_count": 0, "repetitions": 0, "interval_days": 0,
                "ease": 250, "due_at": NOW, "deck_id": None}
    return SimpleNamespace(**{**defaults, **values})


# --- The four grades are the scheduler in different words ------------------------------

def test_every_grade_maps_onto_the_scheduler_the_mastery_engine_replays():
    assert set(GRADES) == set(GRADE_RATINGS)
    # Again is a lapse to SM-2; the other three are passes of increasing ease.
    assert rating_for(AGAIN) < 3
    assert 3 <= rating_for(HARD) < rating_for(GOOD) < rating_for(EASY) <= 5


def test_a_grade_and_its_rating_are_the_same_review():
    for grade in GRADES:
        rating = rating_for(grade)
        assert grade_for(rating) == grade
        by_grade = ReviewRequest(grade=grade, review_count=0).resolved_rating()
        by_rating = ReviewRequest(rating=rating, review_count=0).resolved_rating()
        assert by_grade == by_rating == rating


def test_a_rating_with_no_exact_grade_is_reported_as_unknown():
    # Reviews recorded before grades existed used the full 0-5 range. A rating of 2 is
    # not rounded to the nearest grade; it simply has none.
    assert grade_for(2) is None
    assert grade_for(0) is None


def test_a_review_says_how_it_went_exactly_once():
    with pytest.raises(ValidationError):
        ReviewRequest(review_count=0)
    with pytest.raises(ValidationError):
        ReviewRequest(rating=4, grade="good", review_count=0)
    # The old shape still validates, which is what keeps existing clients working.
    assert ReviewRequest(rating=4, review_count=0).resolved_rating() == 4


def test_again_resets_progress_and_the_others_do_not():
    studied = card(review_count=3, repetitions=3, interval_days=15, ease=260)
    preview = preview_schedule(studied, NOW)
    assert preview[AGAIN]["resets_progress"] is True
    assert preview[AGAIN]["interval_days"] == 1
    for grade in (HARD, GOOD, EASY):
        assert preview[grade]["resets_progress"] is False
        assert preview[grade]["interval_days"] > 1
        assert preview[grade]["due_at"] == NOW + timedelta(
            days=preview[grade]["interval_days"])


def test_the_preview_is_the_scheduler_itself_rather_than_an_approximation():
    studied = card(review_count=2, repetitions=2, interval_days=6, ease=250)
    preview = preview_schedule(studied, NOW)
    for grade in GRADES:
        _, _, interval = sm2(studied.ease, studied.repetitions, studied.interval_days,
                             rating_for(grade))
        assert preview[grade]["interval_days"] == interval


# --- Card states come from the card's own schedule ------------------------------------

def test_a_card_is_new_until_it_has_been_reviewed():
    assert card_state(card()) == NEW
    assert card_state(card(review_count=1, repetitions=1, interval_days=1)) == LEARNING


def test_a_lapsed_card_is_relearning_rather_than_new_again():
    lapsed = card(review_count=5, repetitions=0, interval_days=1)
    # It has history, so calling it new would lose that.
    assert card_state(lapsed) == RELEARNING


def test_states_follow_the_interval():
    assert card_state(card(review_count=2, repetitions=2, interval_days=6)) == LEARNING
    assert card_state(card(review_count=3, repetitions=3, interval_days=7)) == YOUNG
    assert card_state(card(review_count=4, repetitions=4, interval_days=20)) == YOUNG
    assert card_state(card(review_count=5, repetitions=5, interval_days=21)) == MATURE


def test_counting_states_covers_every_card_exactly_once():
    cards = [card(), card(review_count=1, repetitions=1, interval_days=1),
             card(review_count=9, repetitions=0, interval_days=1),
             card(review_count=6, repetitions=6, interval_days=40)]
    counts = state_counts(cards)
    assert set(counts) == set(CARD_STATES)
    assert sum(counts.values()) == len(cards)
    assert counts[NEW] == counts[LEARNING] == counts[RELEARNING] == counts[MATURE] == 1


def test_a_card_describes_whether_it_is_due_and_by_how_long():
    overdue = card(review_count=1, repetitions=1, interval_days=3,
                   due_at=NOW - timedelta(days=2), ease=245)
    described = describe_card(overdue, NOW)
    assert described["due"] is True
    assert described["overdue_days"] == 2.0
    assert described["ease_factor"] == 2.45
    waiting = describe_card(card(due_at=NOW + timedelta(days=1)), NOW)
    assert waiting["due"] is False
    # Not zero: it is not overdue at all, which is a different statement.
    assert waiting["overdue_days"] is None


# --- Streaks are counted, never invented ----------------------------------------------

def test_a_student_who_has_reviewed_nothing_has_no_streak():
    assert streak(set(), NOW.date()) == {
        "current": 0, "longest": 0, "last_review_on": None, "active_today": False,
    }


def test_a_streak_counts_consecutive_days_ending_today_or_yesterday():
    today = date(2026, 11, 12)
    days = {today, today - timedelta(days=1), today - timedelta(days=2)}
    assert streak(days, today)["current"] == 3
    # Reviewed last night and not yet today: nothing has been broken.
    yesterday_only = {today - timedelta(days=1), today - timedelta(days=2)}
    counted = streak(yesterday_only, today)
    assert counted["current"] == 2
    assert counted["active_today"] is False


def test_a_gap_breaks_the_streak_rather_than_being_bridged():
    today = date(2026, 11, 12)
    stale = {today - timedelta(days=4), today - timedelta(days=5)}
    counted = streak(stale, today)
    assert counted["current"] == 0
    # The longest run is still history and is reported as such.
    assert counted["longest"] == 2
    assert counted["last_review_on"] == today - timedelta(days=4)


def test_review_days_are_counted_in_the_student_s_own_timezone():
    kolkata = ZoneInfo("Asia/Kolkata")
    # 20:00 UTC on the 11th is 01:30 on the 12th in Kolkata.
    late = datetime(2026, 11, 11, 20, 0, tzinfo=UTC)
    assert review_days([late], UTC_ZONE) == {date(2026, 11, 11)}
    assert review_days([late], kolkata) == {date(2026, 11, 12)}
    assert review_days([None], UTC_ZONE) == set()


# --- The revision queue ----------------------------------------------------------------

def test_the_queue_separates_due_today_from_overdue():
    cards = [
        card(due_at=NOW - timedelta(days=3), review_count=1, repetitions=1,
             interval_days=2),
        card(due_at=NOW - timedelta(hours=2), review_count=1, repetitions=1,
             interval_days=2),
        card(due_at=NOW + timedelta(days=1)),
    ]
    summary = queue_summary(cards, [], UTC_ZONE, NOW)
    assert summary["due"] == 2
    assert summary["overdue"] == 1
    assert summary["due_today"] == 1
    assert summary["total"] == 3
    assert summary["streak"]["current"] == 0


def test_the_queue_groups_what_is_due_by_deck():
    deck_one, deck_two = uuid4(), uuid4()
    cards = [
        card(due_at=NOW, deck_id=deck_one), card(due_at=NOW, deck_id=deck_one),
        card(due_at=NOW, deck_id=deck_two), card(due_at=NOW, deck_id=None),
        card(due_at=NOW + timedelta(days=5), deck_id=deck_one),
    ]
    summary = queue_summary(cards, [], UTC_ZONE, NOW)
    assert summary["due_by_deck"] == {deck_one: 2, deck_two: 1, None: 1}


# --- Decks organise without rescheduling -----------------------------------------------

def service_with(db):
    from app.services.flashcard_service import FlashcardService

    service = FlashcardService(db, SimpleNamespace(id=uuid4()))
    service.course_access = Mock()
    return service


def test_filing_a_card_leaves_its_schedule_exactly_as_it_was(monkeypatch):
    from app.models.flashcard_deck import FlashcardDeck

    course_id = uuid4()
    deck = FlashcardDeck(id=uuid4(), user_id=uuid4(), course_id=course_id, name="Unit I")
    moved = card(review_count=4, repetitions=4, interval_days=17, ease=265,
                 due_at=NOW + timedelta(days=17))
    moved.course_id = course_id
    before = (moved.ease, moved.repetitions, moved.interval_days, moved.due_at,
              moved.review_count)
    db = Mock()
    db.scalars.return_value = [moved]
    service = service_with(db)
    service.get_deck = Mock(return_value=deck)
    outcome = service.file_cards(FileCards(card_ids=[moved.id], deck_id=deck.id))
    assert outcome == {"moved": 1, "deck_id": deck.id}
    assert moved.deck_id == deck.id
    # Tidying is not rescheduling.
    assert (moved.ease, moved.repetitions, moved.interval_days, moved.due_at,
            moved.review_count) == before


def test_a_card_cannot_join_a_deck_in_another_course():
    from app.models.flashcard_deck import FlashcardDeck

    deck = FlashcardDeck(id=uuid4(), user_id=uuid4(), course_id=uuid4(), name="Unit I")
    stranger = card()
    stranger.course_id = uuid4()
    db = Mock()
    db.scalars.return_value = [stranger]
    service = service_with(db)
    service.get_deck = Mock(return_value=deck)
    with pytest.raises(HTTPException) as refused:
        service.file_cards(FileCards(card_ids=[stranger.id], deck_id=deck.id))
    assert refused.value.status_code == 422


def test_unfiling_a_card_needs_no_deck():
    filed = card(deck_id=uuid4())
    filed.course_id = uuid4()
    db = Mock()
    db.scalars.return_value = [filed]
    service = service_with(db)
    outcome = service.file_cards(FileCards(card_ids=[filed.id], deck_id=None))
    assert filed.deck_id is None
    assert outcome["deck_id"] is None


def test_filing_refuses_when_a_card_is_not_the_student_s_own():
    mine, theirs = card(), card()
    mine.course_id = uuid4()
    db = Mock()
    # The query is scoped to this student, so somebody else's card simply is not found.
    db.scalars.return_value = [mine]
    service = service_with(db)
    with pytest.raises(HTTPException) as refused:
        service.file_cards(FileCards(card_ids=[mine.id, theirs.id], deck_id=None))
    assert refused.value.status_code == 404


def test_another_student_s_deck_is_not_found():
    db = Mock()
    db.scalar.return_value = None
    service = service_with(db)
    with pytest.raises(HTTPException) as refused:
        service.get_deck(uuid4())
    assert refused.value.status_code == 404
