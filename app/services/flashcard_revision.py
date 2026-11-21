"""Grades, card states and the revision queue.

Three things live here, all of them derived from what the card already records rather
than from anything new stored beside it.

**The four grades.** Students rate a recall as Again, Hard, Good or Easy, which is what
every spaced-repetition tool they have used asks for. These map onto the SM-2 ratings the
scheduler already takes, so `sm2()` is reused exactly as it is — the same function the
mastery engine replays. Nothing about the algorithm changed; only the words the student
sees.

**Card states.** New, learning, young, mature, relearning. Derived from the card's own
`review_count`, `repetitions` and `interval_days`, so there is no state column to drift
out of step with the schedule, and a card that lapses is visibly *relearning* rather than
silently counted as new.

**The streak.** Consecutive days with at least one recorded review, counted from the
student's own review rows in their own time zone. If they have never reviewed anything it
is zero and says so. Nothing here invents a streak, extends one over a gap, or counts a
day on which nothing happened.
"""
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo


AGAIN = "again"
HARD = "hard"
GOOD = "good"
EASY = "easy"
GRADES = (AGAIN, HARD, GOOD, EASY)

# What each grade means to SM-2. Anything below 3 is a lapse there, which is exactly
# what "Again" is; the three passing grades separate how easily it came back.
GRADE_RATINGS = {AGAIN: 1, HARD: 3, GOOD: 4, EASY: 5}
RATING_GRADES = {1: AGAIN, 3: HARD, 4: GOOD, 5: EASY}

GRADE_LABELS = {
    AGAIN: "I did not recall it",
    HARD: "I recalled it with difficulty",
    GOOD: "I recalled it",
    EASY: "I recalled it easily",
}

NEW = "new"
LEARNING = "learning"
YOUNG = "young"
MATURE = "mature"
RELEARNING = "relearning"
CARD_STATES = (NEW, LEARNING, YOUNG, MATURE, RELEARNING)

# Where a card sits once it is being scheduled. A card seen often enough that its
# interval has stretched past three weeks is what every scheduler calls mature.
YOUNG_FROM_DAYS = 7
MATURE_FROM_DAYS = 21


def rating_for(grade: str) -> int:
    """The SM-2 rating a grade stands for."""
    return GRADE_RATINGS[grade]


def grade_for(rating: int) -> str | None:
    """The grade a stored rating corresponds to, where one does.

    Older reviews were recorded as a raw 0-5 rating, so some have no exact grade. That
    is reported as unknown rather than rounded to the nearest one.
    """
    return RATING_GRADES.get(rating)


def card_state(card) -> str:
    """Where this card is in its life, derived from its own schedule."""
    if not card.review_count:
        return NEW
    if not card.repetitions:
        # Reviewed before, but the streak of successful recalls was reset by a lapse.
        return RELEARNING
    interval = card.interval_days or 0
    if interval >= MATURE_FROM_DAYS:
        return MATURE
    if interval >= YOUNG_FROM_DAYS:
        return YOUNG
    return LEARNING


def describe_card(card, now: datetime) -> dict:
    """The scheduling facts a review screen needs, none of them newly stored."""
    due_at = card.due_at
    if due_at is not None and due_at.tzinfo is None:
        due_at = due_at.replace(tzinfo=UTC)
    overdue_days = None
    if due_at is not None and now >= due_at:
        overdue_days = round((now - due_at).total_seconds() / 86400, 2)
    return {
        "state": card_state(card),
        "due": bool(due_at is not None and now >= due_at),
        "overdue_days": overdue_days,
        # Ease is SM-2's own number, in hundredths, shown as the factor it is.
        "ease_factor": round((card.ease or 250) / 100, 2),
    }


def preview_schedule(card, now: datetime) -> dict[str, dict]:
    """What each grade would do to this card, worked out with the real scheduler.

    Shown before the student commits, so the choice is informed rather than a guess at
    what the buttons mean. It calls `sm2` itself rather than approximating it, so the
    preview cannot drift from what actually happens.
    """
    # Imported here rather than at module scope: the flashcard service imports this
    # module for card states, so a top-level import would close the circle.
    from app.services.flashcard_service import sm2

    preview = {}
    for grade in GRADES:
        _, repetitions, interval = sm2(card.ease or 250, card.repetitions or 0,
                                       card.interval_days or 0, rating_for(grade))
        preview[grade] = {
            "interval_days": interval,
            "due_at": now + timedelta(days=interval),
            "resets_progress": repetitions == 0,
        }
    return preview


def review_days(reviews, zone: ZoneInfo) -> set[date]:
    """The distinct local dates on which this student recorded a review."""
    days = set()
    for reviewed_at in reviews:
        if reviewed_at is None:
            continue
        moment = reviewed_at if reviewed_at.tzinfo else reviewed_at.replace(tzinfo=UTC)
        days.add(moment.astimezone(zone).date())
    return days


def streak(days: set[date], today: date) -> dict:
    """Consecutive days of review ending today or yesterday.

    Ending yesterday still counts: a student who reviewed last night and has not yet
    opened the app today has not broken anything. A longer gap has, and is reported as
    zero rather than as the old number.
    """
    if not days:
        return {"current": 0, "longest": 0, "last_review_on": None,
                "active_today": False}
    anchor = today if today in days else today - timedelta(days=1)
    current = 0
    if anchor in days:
        cursor = anchor
        while cursor in days:
            current += 1
            cursor -= timedelta(days=1)
    longest = run = 0
    previous = None
    for day in sorted(days):
        run = run + 1 if previous is not None and day - previous == timedelta(days=1) else 1
        longest = max(longest, run)
        previous = day
    return {"current": current, "longest": longest,
            "last_review_on": max(days), "active_today": today in days}


def state_counts(cards) -> dict[str, int]:
    counts = dict.fromkeys(CARD_STATES, 0)
    for card in cards:
        counts[card_state(card)] += 1
    return counts


def queue_summary(cards, reviews, zone: ZoneInfo, now: datetime) -> dict:
    """Everything the revision queue screen reports, from the student's own rows."""
    today = now.astimezone(zone).date()
    due, overdue = [], []
    for card in cards:
        due_at = card.due_at
        if due_at is None:
            continue
        if due_at.tzinfo is None:
            due_at = due_at.replace(tzinfo=UTC)
        if now < due_at:
            continue
        due.append(card)
        if due_at.astimezone(zone).date() < today:
            overdue.append(card)
    per_deck = defaultdict(int)
    for card in due:
        per_deck[card.deck_id] += 1
    return {
        "due": len(due),
        "overdue": len(overdue),
        "due_today": len(due) - len(overdue),
        "states": state_counts(cards),
        "total": len(cards),
        "streak": streak(review_days(reviews, zone), today),
        "due_by_deck": dict(per_deck),
    }
