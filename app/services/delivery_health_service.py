"""Whether teaching is actually being delivered, course by course.

Written from the point of view of the person accountable for it. A head of department
does not want forty courses on a screen; they want the five that need them this week,
each with the reason stated plainly enough to raise with a colleague without having to
re-derive it.

## What this measures, and what it refuses to

Three signals exist for every course, whatever else is configured:

* **Lectures delivered**, and when the last one was.
* **Published against delivered.** A lecture taught but with notes unapproved is the most
  actionable fact in the system: the class happened and the students cannot revise it.
* **Silence.** Days since the last lecture, compared with how often that course normally
  runs — because "nothing for nine days" means something different on a course that meets
  weekly than on one that meets daily.

Two more are shown only where they exist, and reported as absent rather than as zero:

* **Syllabus coverage against the term calendar.** This is the only honest measure of
  "behind", because it is the only one with a plan to be behind. It needs a syllabus with
  mapped topics and a term with dates; without both, no such claim is made.
* **Cohort understanding**, which stays in `institution_academic_service` where the
  minimum-cohort rule lives.

Deliberately absent:

* **No teacher score, and no league table.** Ranking colleagues on a number computed from
  partial data is a management artefact, not a measurement, and it would make every
  teacher's incentive to avoid recording work rather than to do it. Courses are ranked by
  how much attention they need; teachers are named because someone has to be spoken to.
* **No invented schedule.** A course with no syllabus is reported as having no syllabus.
  Saying "35% behind" where nothing says what should have happened by now would be
  fabrication with a percent sign on it.
* **Nothing about individual students.** Delivery is about teaching. What students
  demonstrated is aggregate-only and lives elsewhere.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from statistics import median
from uuid import UUID

# A course that has not been taught for this long, with no other explanation, is worth
# a look. Set against a fortnight because most timetables repeat weekly and missing one
# slot is noise, while missing two is a pattern.
SILENT_DAYS = 14

# Published-against-delivered. One lecture awaiting notes is ordinary and self-resolving;
# a standing queue of three means students are revising from nothing.
BACKLOG_CONCERN = 3

# How far behind the calendar a course may fall before it is raised. Coverage naturally
# lags elapsed time — a term's last week is revision, not new material — so this is
# generous on purpose, and only ever applied where a real syllabus and real term dates
# exist.
SCHEDULE_SLACK = 0.20

# Severity order, used for ranking and for deciding what to show first.
SEVERITY = {"attention": 2, "watch": 1, "fine": 0, "unknown": 0}


@dataclass
class Flag:
    """One reason a course needs attention, in words that can be read aloud.

    `detail` is written to be quotable in a conversation with the person who teaches
    the course, which is the whole point of surfacing it.
    """

    code: str
    severity: str
    summary: str
    detail: str

    def as_dict(self) -> dict:
        return {"code": self.code, "severity": self.severity,
                "summary": self.summary, "detail": self.detail}


def _percent(value: float) -> str:
    """Rounded half up, as the screen rounds. Python's own formatting rounds half to
    even, so one course read "13%" in its figures and "12%" in the sentence below."""
    return f"{int(value * 100 + 0.5)}%"


def _days_between(earlier: datetime | date | None, later: date) -> int | None:
    if earlier is None:
        return None
    if isinstance(earlier, datetime):
        earlier = earlier.astimezone(UTC).date() if earlier.tzinfo else earlier.date()
    return (later - earlier).days


def cadence_days(lecture_dates: list[date]) -> float | None:
    """How often this course normally runs, from its own history.

    The median gap rather than the mean, because one three-week holiday in the middle
    of a term should not redefine a weekly course as fortnightly. Needs three lectures
    to say anything; below that there is no pattern to find, only two points.
    """
    if len(lecture_dates) < 3:
        return None
    ordered = sorted(lecture_dates)
    gaps = [(later - earlier).days
            for earlier, later in zip(ordered, ordered[1:])
            if (later - earlier).days > 0]
    return median(gaps) if gaps else None


def term_elapsed(start: date | None, end: date | None, today: date) -> float | None:
    """How much of the term has passed, as a fraction.

    `None` when there is no term, which is a different answer from 0.0 and must stay
    distinguishable: one means "the term has not started", the other "nobody has told
    us when the term is".
    """
    if start is None or end is None or end <= start:
        return None
    if today <= start:
        return 0.0
    if today >= end:
        return 1.0
    return (today - start).days / (end - start).days


def assess(*, lectures: int, published: int, last_lecture: date | None,
           lecture_dates: list[date], coverage: float | None,
           elapsed: float | None, has_syllabus: bool, today: date,
           term_start: date | None = None) -> list[Flag]:
    """Every reason this course needs attention. Empty means it does not."""
    flags: list[Flag] = []

    if not lectures and elapsed == 0.0:
        # The term has not begun, so an empty course is exactly what it should be.
        # Flagging it put a course nobody could have taught yet at the top of the
        # administrator's page, above courses with real problems — and a dashboard
        # that cries wolf in its first line teaches people to stop reading it.
        when = (f"on {term_start:%d %B %Y}".replace(" 0", " ")
                if term_start and term_start > today else "today")
        return [Flag(
            "not_started", "unknown",
            "Term has not started",
            f"The term for this course starts {when}. Nothing is expected to be "
            "recorded before then.",
        )]

    if not lectures:
        flags.append(Flag(
            "no_lectures", "attention",
            "No lectures recorded",
            "Nothing has been recorded against this course, so students have no "
            "material at all. This may be a course that has not started.",
        ))
        # Every other delivery signal is meaningless without a first lecture, so
        # nothing below is worth saying.
        return flags

    backlog = max(0, lectures - published)
    if backlog >= BACKLOG_CONCERN:
        flags.append(Flag(
            "unpublished_backlog", "attention",
            f"{backlog} lectures taught but not published",
            f"{published} of {lectures} lectures have approved notes. The other "
            f"{backlog} were delivered but students cannot revise from them until "
            "the notes are approved.",
        ))
    elif backlog:
        flags.append(Flag(
            "unpublished_backlog", "watch",
            f"{backlog} lecture{'s' if backlog > 1 else ''} awaiting notes",
            f"{published} of {lectures} lectures are published. A short queue is "
            "normal; it is worth a look if it stops moving.",
        ))

    quiet = _days_between(last_lecture, today)
    normal = cadence_days(lecture_dates)
    if quiet is not None:
        # Judged against this course's own rhythm first, and against a flat fortnight
        # only when there is no rhythm to judge against yet.
        if normal is not None and quiet > max(normal * 2.5, 10):
            flags.append(Flag(
                "silent", "attention",
                f"No lecture for {quiet} days",
                f"This course normally runs about every {normal:.0f} days, so the "
                f"gap is unusual for it rather than merely long.",
            ))
        elif normal is None and quiet > SILENT_DAYS:
            flags.append(Flag(
                "silent", "watch",
                f"No lecture for {quiet} days",
                "Too few lectures so far to know this course's normal rhythm, so "
                "this is reported as a gap rather than as unusual.",
            ))

    if not has_syllabus:
        flags.append(Flag(
            "no_syllabus", "watch",
            "No syllabus to measure against",
            "Delivery can be counted but not compared with a plan. Whether this "
            "course is on schedule cannot be answered until a syllabus is uploaded "
            "and its topics are mapped.",
        ))
    elif coverage is not None and elapsed is not None:
        behind = elapsed - coverage
        if behind > SCHEDULE_SLACK:
            flags.append(Flag(
                "behind_syllabus", "attention",
                f"{_percent(coverage)} of the syllabus covered, {_percent(elapsed)} of term gone",
                f"Coverage trails the calendar by {_percent(behind)}. Some lag is normal "
                "late in a term when time goes to revision; this is beyond that.",
            ))
        elif behind > SCHEDULE_SLACK / 2:
            flags.append(Flag(
                "behind_syllabus", "watch",
                f"{_percent(coverage)} covered against {_percent(elapsed)} of term",
                "Slightly behind the calendar. Worth a word rather than an "
                "intervention.",
            ))

    return flags


def worst(flags: list[Flag]) -> str:
    """The standing of a course, which is the standing of its worst flag."""
    if not flags:
        return "fine"
    return max((flag.severity for flag in flags), key=SEVERITY.__getitem__)


def course_health(*, course: dict, today: date) -> dict:
    """One course's delivery, assessed.

    `course` carries what the caller read from the database: `id`, `code`, `name`,
    `teacher`, `lectures`, `published`, `lecture_dates`, `coverage`, `has_syllabus`,
    `term_start`, `term_end`, `students`.
    """
    lecture_dates: list[date] = sorted(course.get("lecture_dates") or [])
    last_lecture = lecture_dates[-1] if lecture_dates else None
    elapsed = term_elapsed(course.get("term_start"), course.get("term_end"), today)
    coverage = course.get("coverage")
    flags = assess(
        lectures=int(course.get("lectures") or 0),
        published=int(course.get("published") or 0),
        last_lecture=last_lecture,
        lecture_dates=lecture_dates,
        coverage=coverage,
        elapsed=elapsed,
        has_syllabus=bool(course.get("has_syllabus")),
        today=today,
        term_start=course.get("term_start"),
    )
    lectures = int(course.get("lectures") or 0)
    published = int(course.get("published") or 0)
    return {
        "course_id": str(course["id"]),
        "code": course.get("code"),
        "name": course.get("name"),
        "teacher": course.get("teacher"),
        "teacher_id": str(course["teacher_id"]) if course.get("teacher_id") else None,
        "students": int(course.get("students") or 0),
        "delivery": {
            "lectures": lectures,
            "published": published,
            "backlog": max(0, lectures - published),
            # A share rather than a verdict: it is the one number here that compares
            # cleanly across courses of different sizes.
            "published_share": (published / lectures) if lectures else None,
            "last_lecture": last_lecture.isoformat() if last_lecture else None,
            "days_since_lecture": _days_between(last_lecture, today),
            "normal_gap_days": cadence_days(lecture_dates),
        },
        "schedule": {
            "has_syllabus": bool(course.get("has_syllabus")),
            "coverage": coverage,
            "term_elapsed": elapsed,
            # Only meaningful with both halves; `None` says so instead of implying 0.
            "behind_by": (elapsed - coverage)
            if (coverage is not None and elapsed is not None) else None,
        },
        "standing": worst(flags),
        "flags": [flag.as_dict() for flag in flags],
    }


def delivery_timeline(courses: list[dict], today: date, weeks: int = 12) -> list[dict]:
    """Lectures delivered and published per week, for the whole scope.

    A chart of this answers the question an overview cannot: whether the institution is
    speeding up, slowing down, or publishing at a different rate from teaching.
    """
    # Weeks run Monday to Sunday and are labelled by the Monday, so the current
    # part-week is visibly partial rather than looking like a collapse.
    this_monday = today - timedelta(days=today.weekday())
    buckets = [this_monday - timedelta(weeks=offset)
               for offset in range(weeks - 1, -1, -1)]
    index = {monday: position for position, monday in enumerate(buckets)}
    delivered = [0] * weeks
    published = [0] * weeks
    waiting = [0] * weeks

    for course in courses:
        for when in course.get("waiting_dates") or []:
            position = index.get(when - timedelta(days=when.weekday()))
            if position is not None:
                waiting[position] += 1
        for when in course.get("lecture_dates") or []:
            monday = when - timedelta(days=when.weekday())
            position = index.get(monday)
            if position is not None:
                delivered[position] += 1
        for when in course.get("published_dates") or []:
            monday = when - timedelta(days=when.weekday())
            position = index.get(monday)
            if position is not None:
                published[position] += 1

    return [
        {"week_start": monday.isoformat(), "delivered": delivered[position],
         "published": published[position],
         # Of the classes taught that week, how many students still cannot read.
         "waiting": min(waiting[position], delivered[position]),
         "partial": monday == this_monday}
        for position, monday in enumerate(buckets)
    ]


def build_dashboard(courses: list[dict], today: date | None = None) -> dict:
    """The whole delivery picture for one scope."""
    today = today or datetime.now(UTC).date()
    assessed = [course_health(course=course, today=today) for course in courses]

    # Ranked by how much attention is wanted: worst standing first, then the largest
    # publication backlog, then the longest silence. Ties broken by name so the order
    # is stable between refreshes and an HOD can trust their place in the list.
    def rank(item: dict):
        return (
            -SEVERITY[item["standing"]],
            -len([f for f in item["flags"] if f["severity"] == "attention"]),
            -item["delivery"]["backlog"],
            -(item["delivery"]["days_since_lecture"] or 0),
            (item["name"] or "").casefold(),
        )

    ordered = sorted(assessed, key=rank)
    needs_attention = [item for item in ordered if item["standing"] == "attention"]
    watch = [item for item in ordered if item["standing"] == "watch"]

    lectures = sum(item["delivery"]["lectures"] for item in assessed)
    published = sum(item["delivery"]["published"] for item in assessed)
    measurable = [item for item in assessed
                  if item["schedule"]["coverage"] is not None
                  and item["schedule"]["term_elapsed"] is not None]

    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "as_of": today.isoformat(),
        "totals": {
            "courses": len(assessed),
            "lectures": lectures,
            "published": published,
            "backlog": max(0, lectures - published),
            "published_share": (published / lectures) if lectures else None,
            "needs_attention": len(needs_attention),
            "watch": len(watch),
            "fine": len(assessed) - len(needs_attention) - len(watch),
            # How much of the scope can be judged against a plan at all. An HOD
            # should know when most of their courses cannot be, because that is a
            # finding about the institution rather than about any course.
            "schedule_measurable": len(measurable),
        },
        "courses": ordered,
        "needs_attention": needs_attention,
        "timeline": delivery_timeline(courses, today),
        # One line per reason, so the dashboard can say "three courses are behind,
        # four have an unpublished queue" without the reader counting cards.
        "by_reason": _by_reason(assessed),
        "basis": (
            "Counted from lectures recorded and notes approved. A course with no "
            "syllabus is reported as unmeasurable against a plan rather than as "
            "behind: nothing says what should have been taught by now. Nothing here "
            "describes an individual student."
        ),
    }


def _by_reason(assessed: list[dict]) -> list[dict]:
    reasons: dict[str, dict] = {}
    for item in assessed:
        for flag in item["flags"]:
            entry = reasons.setdefault(flag["code"], {
                "code": flag["code"], "summary": flag["summary"],
                "courses": 0, "attention": 0,
            })
            entry["courses"] += 1
            if flag["severity"] == "attention":
                entry["attention"] += 1
    return sorted(reasons.values(), key=lambda entry: (-entry["attention"],
                                                       -entry["courses"]))
