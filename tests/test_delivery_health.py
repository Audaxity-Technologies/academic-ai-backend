"""Delivery oversight: whether teaching is reaching students, course by course.

The risk in this feature is not that a number is wrong. It is that a plausible number
gets attached to a colleague's name and acted on. So these tests fix what it may and may
not claim as firmly as they fix the arithmetic:

* a course with no syllabus is never called "behind", because nothing says what should
  have been taught by now;
* silence is judged against a course's own rhythm, not a flat threshold, so a fortnightly
  course is not flagged for behaving fortnightly;
* no teacher is scored or ranked.
"""
from datetime import date, timedelta

from app.services.delivery_health_service import (
    BACKLOG_CONCERN, SCHEDULE_SLACK, assess, build_dashboard, cadence_days,
    course_health, delivery_timeline, term_elapsed, worst,
)

TODAY = date(2026, 11, 18)


def weekly(count: int, *, until: date = TODAY, step: int = 7) -> list[date]:
    """`count` lectures, one every `step` days, ending `until`."""
    return [until - timedelta(days=step * offset) for offset in range(count)][::-1]


def course(**over) -> dict:
    base = {
        "id": "11111111-1111-1111-1111-111111111111",
        "code": "PHY-101", "name": "Physics",
        "teacher": "A Teacher", "teacher_id": "22222222-2222-2222-2222-222222222222",
        "students": 30,
        "lecture_dates": weekly(6),
        "published_dates": weekly(6),
        "lectures": 6, "published": 6,
        "has_syllabus": True, "coverage": 0.6,
        "term_start": date(2026, 9, 1), "term_end": date(2026, 12, 20),
    }
    base.update(over)
    return base


def codes(flags) -> set[str]:
    return {flag.code for flag in flags}


# --- What it refuses to claim ---------------------------------------------------------

def test_a_course_without_a_syllabus_is_never_called_behind():
    """The central restraint. Without a plan there is nothing to be behind."""
    flags = assess(lectures=6, published=6, last_lecture=TODAY,
                   lecture_dates=weekly(6), coverage=None, elapsed=0.9,
                   has_syllabus=False, today=TODAY)
    assert "behind_syllabus" not in codes(flags)
    # It says what is missing instead, which is actionable in a different way.
    assert "no_syllabus" in codes(flags)


def test_coverage_without_a_term_calendar_makes_no_schedule_claim():
    # Half the comparison present is not a comparison.
    flags = assess(lectures=6, published=6, last_lecture=TODAY,
                   lecture_dates=weekly(6), coverage=0.1, elapsed=None,
                   has_syllabus=True, today=TODAY)
    assert "behind_syllabus" not in codes(flags)


def test_no_term_is_reported_as_unknown_not_as_the_start_of_term():
    # 0.0 would mean "term has not begun" and would make every course look ahead of
    # schedule. None means nobody has said when the term is.
    assert term_elapsed(None, None, TODAY) is None
    assert term_elapsed(date(2026, 12, 1), date(2026, 12, 20), TODAY) == 0.0


def test_the_dashboard_says_how_many_courses_can_be_judged_at_all():
    measurable = course()
    unmeasurable = course(id="33333333-3333-3333-3333-333333333333",
                          has_syllabus=False, coverage=None)
    dashboard = build_dashboard([measurable, unmeasurable], TODAY)
    # An institution where most courses cannot be judged against a plan is a finding
    # about the institution, and the HOD should see it rather than a reassuring number.
    assert dashboard["totals"]["schedule_measurable"] == 1
    assert dashboard["totals"]["courses"] == 2


def test_nothing_in_the_dashboard_scores_or_ranks_a_teacher():
    dashboard = build_dashboard([course(), course(
        id="33333333-3333-3333-3333-333333333333", teacher="B Teacher",
        lectures=9, published=2, published_dates=weekly(2))], TODAY)
    rendered = repr(dashboard).casefold()
    for forbidden in ("score", "rating", "rank:", "league", "percentile",
                      "performance_score"):
        assert forbidden not in rendered, f"dashboard scores staff: {forbidden!r}"
    # Teachers are named — someone has to be spoken to — but only alongside a course.
    assert all("teacher" in item for item in dashboard["courses"])


# --- The publication backlog, which is the most actionable signal ---------------------

def test_delivered_but_unpublished_is_raised():
    flags = assess(lectures=8, published=3, last_lecture=TODAY,
                   lecture_dates=weekly(8), coverage=0.6, elapsed=0.6,
                   has_syllabus=True, today=TODAY)
    backlog = next(flag for flag in flags if flag.code == "unpublished_backlog")
    assert backlog.severity == "attention"
    # The wording has to be quotable to the person who teaches the course.
    assert "3 of 8" in backlog.detail
    assert "cannot revise" in backlog.detail


def test_a_short_queue_is_a_watch_not_an_alarm():
    flags = assess(lectures=6, published=5, last_lecture=TODAY,
                   lecture_dates=weekly(6), coverage=0.6, elapsed=0.6,
                   has_syllabus=True, today=TODAY)
    backlog = next(flag for flag in flags if flag.code == "unpublished_backlog")
    assert backlog.severity == "watch"
    assert "normal" in backlog.detail


def test_one_lecture_behind_is_not_pluralised():
    flags = assess(lectures=2, published=1, last_lecture=TODAY,
                   lecture_dates=[TODAY], coverage=0.6, elapsed=0.6,
                   has_syllabus=True, today=TODAY)
    backlog = next(flag for flag in flags if flag.code == "unpublished_backlog")
    assert "1 lecture awaiting" in backlog.summary


def test_everything_published_raises_nothing():
    flags = assess(lectures=6, published=6, last_lecture=TODAY,
                   lecture_dates=weekly(6), coverage=0.62, elapsed=0.7,
                   has_syllabus=True, today=TODAY)
    assert flags == []
    assert worst(flags) == "fine"


def test_the_backlog_threshold_is_the_documented_one():
    below = assess(lectures=10, published=10 - (BACKLOG_CONCERN - 1),
                   last_lecture=TODAY, lecture_dates=weekly(10), coverage=0.6,
                   elapsed=0.6, has_syllabus=True, today=TODAY)
    at = assess(lectures=10, published=10 - BACKLOG_CONCERN, last_lecture=TODAY,
                lecture_dates=weekly(10), coverage=0.6, elapsed=0.6,
                has_syllabus=True, today=TODAY)
    assert next(f for f in below if f.code == "unpublished_backlog").severity == "watch"
    assert next(f for f in at if f.code == "unpublished_backlog").severity == "attention"


# --- Silence, judged against the course's own rhythm ----------------------------------

def test_a_fortnightly_course_is_not_flagged_for_being_fortnightly():
    """The reason cadence exists. A flat threshold would libel this course."""
    dates = weekly(6, step=14)
    flags = assess(lectures=6, published=6, last_lecture=dates[-1],
                   lecture_dates=dates, coverage=0.6, elapsed=0.6,
                   has_syllabus=True, today=dates[-1] + timedelta(days=13))
    assert "silent" not in codes(flags)


def test_a_weekly_course_silent_for_a_month_is_flagged():
    dates = weekly(6)
    flags = assess(lectures=6, published=6, last_lecture=dates[-1],
                   lecture_dates=dates, coverage=0.6, elapsed=0.6,
                   has_syllabus=True, today=dates[-1] + timedelta(days=30))
    silent = next(flag for flag in flags if flag.code == "silent")
    assert silent.severity == "attention"
    # It explains that the gap is unusual *for this course*, not merely long.
    assert "normally runs" in silent.detail


def test_with_too_little_history_silence_is_reported_as_merely_a_gap():
    flags = assess(lectures=2, published=2, last_lecture=TODAY - timedelta(days=20),
                   lecture_dates=[TODAY - timedelta(days=40),
                                  TODAY - timedelta(days=20)],
                   coverage=0.6, elapsed=0.6, has_syllabus=True, today=TODAY)
    silent = next(flag for flag in flags if flag.code == "silent")
    assert silent.severity == "watch"
    assert "Too few lectures" in silent.detail


def test_cadence_needs_a_pattern_before_it_claims_one():
    assert cadence_days([]) is None
    assert cadence_days([TODAY]) is None
    assert cadence_days([TODAY - timedelta(days=7), TODAY]) is None
    assert cadence_days(weekly(4)) == 7


def test_one_long_holiday_does_not_redefine_a_weekly_course():
    # Median, not mean: a three-week break in the middle must not turn a weekly
    # course into a fortnightly one and suppress a real silence later.
    dates = [TODAY - timedelta(days=d) for d in (70, 63, 56, 28, 21, 14, 7, 0)]
    assert cadence_days(dates) == 7


# --- Behind the calendar, where that can be said -------------------------------------

def test_well_behind_the_calendar_is_attention():
    flags = assess(lectures=6, published=6, last_lecture=TODAY,
                   lecture_dates=weekly(6), coverage=0.2, elapsed=0.8,
                   has_syllabus=True, today=TODAY)
    behind = next(flag for flag in flags if flag.code == "behind_syllabus")
    assert behind.severity == "attention"
    assert "20%" in behind.summary and "80%" in behind.summary


def test_a_little_behind_is_a_word_not_an_intervention():
    flags = assess(lectures=6, published=6, last_lecture=TODAY,
                   lecture_dates=weekly(6), coverage=0.6,
                   elapsed=0.6 + SCHEDULE_SLACK * 0.75,
                   has_syllabus=True, today=TODAY)
    behind = next(flag for flag in flags if flag.code == "behind_syllabus")
    assert behind.severity == "watch"


def test_ahead_of_the_calendar_raises_nothing():
    flags = assess(lectures=6, published=6, last_lecture=TODAY,
                   lecture_dates=weekly(6), coverage=0.9, elapsed=0.5,
                   has_syllabus=True, today=TODAY)
    assert "behind_syllabus" not in codes(flags)


# --- A course with nothing in it ------------------------------------------------------

def test_a_course_with_no_lectures_says_only_that():
    flags = assess(lectures=0, published=0, last_lecture=None, lecture_dates=[],
                   coverage=None, elapsed=0.5, has_syllabus=False, today=TODAY)
    # One finding, not five. Every other delivery signal is meaningless before the
    # first lecture, and a wall of flags would bury the one thing that matters.
    assert [flag.code for flag in flags] == ["no_lectures"]
    assert "may be a course that has not started" in flags[0].detail


def test_a_course_whose_term_has_not_begun_is_not_a_problem():
    # It used to be "Needs attention" and headed the administrator's overview,
    # above courses with real trouble, though nothing could have been taught yet.
    start = TODAY + timedelta(days=14)
    flags = assess(lectures=0, published=0, last_lecture=None, lecture_dates=[],
                   coverage=0.0, elapsed=term_elapsed(start, start + timedelta(days=90),
                                                      TODAY),
                   has_syllabus=True, today=TODAY, term_start=start)
    assert [flag.code for flag in flags] == ["not_started"]
    assert worst(flags) not in ("attention", "watch")
    assert "2 December 2026" in flags[0].detail


def test_a_course_whose_term_starts_today_is_not_yet_late():
    flags = assess(lectures=0, published=0, last_lecture=None, lecture_dates=[],
                   coverage=0.0, elapsed=0.0, has_syllabus=True, today=TODAY,
                   term_start=TODAY)
    assert [flag.code for flag in flags] == ["not_started"]
    assert "starts today" in flags[0].detail


def test_an_empty_course_once_the_term_is_running_still_needs_attention():
    flags = assess(lectures=0, published=0, last_lecture=None, lecture_dates=[],
                   coverage=0.0, elapsed=0.1, has_syllabus=True, today=TODAY,
                   term_start=TODAY - timedelta(days=9))
    assert [flag.code for flag in flags] == ["no_lectures"]
    assert worst(flags) == "attention"


def test_a_course_not_yet_started_is_not_counted_as_needing_attention():
    upcoming = course(lectures=0, published=0, lecture_dates=[], coverage=0.0,
                      term_start=TODAY + timedelta(days=3),
                      term_end=TODAY + timedelta(days=93))
    board = build_dashboard([upcoming], today=TODAY)
    assert board["totals"]["needs_attention"] == 0
    assert board["needs_attention"] == []


# --- Ranking is by attention needed, and is stable -----------------------------------

def test_the_worst_courses_come_first():
    healthy = course(id="aaaaaaaa-0000-0000-0000-000000000001", name="Healthy")
    behind = course(id="aaaaaaaa-0000-0000-0000-000000000002", name="Behind",
                    coverage=0.1, elapsed=0.9)
    backlogged = course(id="aaaaaaaa-0000-0000-0000-000000000003", name="Backlogged",
                        lectures=10, published=1, published_dates=weekly(1))
    dashboard = build_dashboard([healthy, behind, backlogged], TODAY)
    assert dashboard["courses"][-1]["name"] == "Healthy"
    assert {item["name"] for item in dashboard["needs_attention"]} == {
        "Behind", "Backlogged"}


def test_the_order_is_stable_between_refreshes():
    # An HOD must be able to trust a course's place in the list; ties are broken by
    # name so two identical courses do not swap on every reload.
    pair = [course(id="aaaaaaaa-0000-0000-0000-00000000000b", name="Beta"),
            course(id="aaaaaaaa-0000-0000-0000-00000000000a", name="Alpha")]
    first = [item["name"] for item in build_dashboard(pair, TODAY)["courses"]]
    second = [item["name"] for item in build_dashboard(pair[::-1], TODAY)["courses"]]
    assert first == second == ["Alpha", "Beta"]


def test_reasons_are_summarised_so_the_cards_need_not_be_counted():
    dashboard = build_dashboard([
        course(id="aaaaaaaa-0000-0000-0000-000000000001", lectures=9, published=1,
               published_dates=weekly(1)),
        course(id="aaaaaaaa-0000-0000-0000-000000000002", lectures=9, published=1,
               published_dates=weekly(1)),
    ], TODAY)
    backlog = next(entry for entry in dashboard["by_reason"]
                   if entry["code"] == "unpublished_backlog")
    assert backlog["courses"] == 2
    assert backlog["attention"] == 2


# --- The timeline that the graph is drawn from ----------------------------------------

def test_the_timeline_separates_teaching_from_publishing():
    # The question an overview cannot answer: whether material is being published at
    # the rate it is being taught.
    taught = weekly(4)
    timeline = delivery_timeline(
        [course(lecture_dates=taught, published_dates=taught[:1])], TODAY, weeks=6)
    assert len(timeline) == 6
    assert sum(week["delivered"] for week in timeline) == 4
    assert sum(week["published"] for week in timeline) == 1


def test_a_week_says_how_many_of_its_own_classes_students_cannot_read():
    # Counted by the week the class was taught. Counting by the day notes were last
    # edited put an old class approved today into this week's column.
    taught = weekly(4)
    timeline = delivery_timeline(
        [course(lecture_dates=taught, waiting_dates=[taught[0]])], TODAY, weeks=6)
    assert sum(week["waiting"] for week in timeline) == 1
    assert all(week["waiting"] <= week["delivered"] for week in timeline)


def test_the_current_week_is_marked_partial():
    timeline = delivery_timeline([course()], TODAY, weeks=4)
    assert timeline[-1]["partial"] is True
    # Otherwise a Monday reading looks like teaching has collapsed.
    assert all(week["partial"] is False for week in timeline[:-1])


def test_the_timeline_runs_oldest_to_newest():
    timeline = delivery_timeline([course()], TODAY, weeks=5)
    weeks = [week["week_start"] for week in timeline]
    assert weeks == sorted(weeks)


def test_lectures_older_than_the_window_are_not_counted_in_it():
    old = [TODAY - timedelta(days=400)]
    timeline = delivery_timeline([course(lecture_dates=old, published_dates=[])],
                                TODAY, weeks=8)
    assert sum(week["delivered"] for week in timeline) == 0


# --- Shape of the whole thing ---------------------------------------------------------

def test_an_empty_institution_is_an_answer_not_an_error():
    dashboard = build_dashboard([], TODAY)
    assert dashboard["totals"]["courses"] == 0
    assert dashboard["totals"]["published_share"] is None   # not 0.0: nothing to share
    assert dashboard["courses"] == []
    assert len(dashboard["timeline"]) == 12


def test_course_health_reports_absence_as_absence():
    health = course_health(course=course(
        lecture_dates=[], published_dates=[], lectures=0, published=0,
        has_syllabus=False, coverage=None, term_start=None, term_end=None,
    ), today=TODAY)
    assert health["delivery"]["last_lecture"] is None
    assert health["delivery"]["published_share"] is None
    assert health["schedule"]["behind_by"] is None
    assert health["standing"] == "attention"


def test_the_basis_is_stated_in_the_response():
    dashboard = build_dashboard([course()], TODAY)
    assert "no syllabus" in dashboard["basis"]
    assert "individual student" in dashboard["basis"]


# --- Raising a concern is authorised by visibility ------------------------------------
# Permissions here come from the membership role, while a scoped assignment decides what
# data a person can see. So a department head is a `member` whose scope is their
# department, and gating the write on an owner-level permission would lock out exactly
# the people the screen is for. The authorisation is therefore "is this course in your
# visible set", and these pin that it is actually checked.

def test_raising_a_concern_checks_the_callers_visible_courses():
    import inspect

    from app.api.v1.institutions import delivery_router

    source = inspect.getsource(delivery_router.raise_concern)
    # The visible-set check is the authorisation. Without it, read permission on the
    # institution would let anyone name a colleague on any course in it.
    assert "collect(db, context)" in source, (
        "raise_concern must re-resolve the caller's visible courses; visibility is "
        "the authorisation boundary here, not the permission alone"
    )
    assert "404" in source or "not found" in source.casefold()


def test_only_the_teacher_concerned_can_acknowledge():
    import inspect

    from app.api.v1.institutions import delivery_router

    source = inspect.getsource(delivery_router.acknowledge)
    # An HOD marking their own nudge as seen would make the field meaningless.
    assert "nudge.teacher_id != user.id" in source
    assert "403" in source


def test_every_nudge_reason_matches_a_real_flag_code():
    from app.models.delivery_nudge import NUDGE_REASONS

    # A nudge must always be traceable to the finding that prompted it, so the
    # vocabularies cannot drift apart.
    flag_codes = {"unpublished_backlog", "silent", "behind_syllabus", "no_syllabus",
                  "no_lectures"}
    assert flag_codes.issubset(set(NUDGE_REASONS))
    assert "other" in NUDGE_REASONS


def test_delivery_coverage_matches_the_teachers_weighted_figure(monkeypatch):
    """The director's coverage is the teacher's weighted figure, as a fraction.

    It used to divide topics mapped under any syllabus version by the active
    version's topic count, so a re-uploaded syllabus read as 100% covered.
    """
    from uuid import uuid4
    from app.services import delivery_repository

    with_plan, without_syllabus = uuid4(), uuid4()
    monkeypatch.setattr(
        delivery_repository, "_coverage_by_course",
        lambda db, ids: {with_plan: {"total_topics": 88, "coverage_percentage": 1.7}},
    )
    coverage = delivery_repository._coverage(None, [with_plan, without_syllabus], {with_plan})
    assert coverage == {with_plan: 0.017}


def test_concern_history_covers_only_courses_the_viewer_can_see(monkeypatch):
    """A member who oversees nothing (a student) must not receive concerns.

    The history was queried for the whole institution, so a student saw every
    concern raised with a teacher, its message and who raised it.
    """
    from types import SimpleNamespace
    from unittest.mock import Mock
    from uuid import uuid4

    from sqlalchemy.dialects import postgresql

    from app.api.v1.institutions import delivery_router

    monkeypatch.setattr(delivery_router, "build_dashboard", lambda courses, today: {})
    # A department head's scope: the page has to be told it is a partial view.
    monkeypatch.setattr(delivery_router, "resolve_scope",
                        lambda db, context: SimpleNamespace(institution_wide=False))
    context = SimpleNamespace()
    institution = uuid4()

    # Sees no courses: no history query at all, and nothing raised.
    monkeypatch.setattr(delivery_router, "collect", lambda db, context: [])
    db = Mock()
    result = delivery_router.delivery(institution, "UTC", context, db)
    assert result["raised"] == {}
    assert result["scope_restricted"] is True
    db.execute.assert_not_called()

    # Sees one course: the history query is limited to it.
    visible = uuid4()
    monkeypatch.setattr(delivery_router, "collect", lambda db, context: [{"id": visible}])
    db = Mock()
    db.execute.return_value.all.return_value = []
    delivery_router.delivery(institution, "UTC", context, db)
    statement = db.execute.call_args.args[0]
    sql = str(statement.compile(dialect=postgresql.dialect(),
                                compile_kwargs={"literal_binds": True}))
    assert "delivery_nudges.course_id IN" in sql and str(visible) in sql


def test_a_course_s_own_dates_are_its_delivery_window():
    """A course's own dates win over its group's calendar.

    The demo physics course runs 30 November to 22 March and its group only has a
    calendar year, so six days in it was reported as "93% of term gone" and far
    behind, while its own teaching plan said it was on schedule.
    """
    from datetime import date
    from types import SimpleNamespace
    from unittest.mock import Mock
    from uuid import uuid4

    from app.services import delivery_repository

    group = uuid4()
    own = SimpleNamespace(id=uuid4(), academic_group_id=group,
                          start_date=date(2026, 11, 30), end_date=date(2027, 3, 22))
    by_group = SimpleNamespace(id=uuid4(), academic_group_id=group,
                               start_date=None, end_date=None)
    half = SimpleNamespace(id=uuid4(), academic_group_id=group,
                           start_date=date(2026, 11, 30), end_date=None)
    alone = SimpleNamespace(id=uuid4(), academic_group_id=None,
                            start_date=date(2026, 11, 30), end_date=date(2027, 3, 22))
    nothing = SimpleNamespace(id=uuid4(), academic_group_id=None,
                              start_date=None, end_date=None)

    db = Mock()
    # The group has no term, only a calendar year.
    db.execute.return_value = [(group, None, None, date(2026, 1, 1), date(2026, 12, 31))]
    windows = delivery_repository._terms(db, [own, by_group, half, alone, nothing])

    assert windows[own.id] == (date(2026, 11, 30), date(2027, 3, 22))
    assert windows[alone.id] == (date(2026, 11, 30), date(2027, 3, 22))
    # Without both dates of its own, a course still uses its group's calendar.
    assert windows[by_group.id] == (date(2026, 1, 1), date(2026, 12, 31))
    assert windows[half.id] == (date(2026, 1, 1), date(2026, 12, 31))
    assert nothing.id not in windows

    # Only courses that need the group calendar cause a query.
    db = Mock()
    delivery_repository._terms(db, [own, alone, nothing])
    db.execute.assert_not_called()
