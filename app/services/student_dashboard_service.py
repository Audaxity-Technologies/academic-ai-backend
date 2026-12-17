"""The student's home screen, assembled in one request.

A dashboard that showed seven sections by calling seven endpoints would issue seven
permission checks, seven round trips and seven chances to half-load. This builds the
whole screen from one authenticated call, reusing the services that already own each
figure rather than recalculating anything.

What it will not do:

* It never reports a number it does not have. A section with no data says so, and says
  what would produce some. Zero is a measurement; absent is not zero.
* It keeps teaching coverage and personal mastery in separate blocks, as everywhere else.
  A taught topic is not an understood one.
* Every recommendation names the observed facts it came from. Nothing is asserted about
  difficulty, importance or effort, because none of that is in the data.
* It reads only the authenticated student's own rows. There is no student identifier in
  the call.
"""
import logging
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from uuid import UUID

from sqlalchemy import and_, func, or_, select

from app.core import features
from app.core.constants import NoteStatus
from app.models.academic_context import AcademicContext
from app.models.announcement import (
    KIND_DEADLINE, KIND_TEST, STATUS_PUBLISHED, Announcement,
)
from app.models.course import Course
from app.models.flashcard import Flashcard
from app.models.lecture import Lecture
from app.models.note import Note
from app.models.practice_exam import PracticeExam
from app.models.student_notification import StudentNotification
from app.models.study_plan import StudyGoal, StudySession
from app.models.syllabus import SyllabusTopic
from app.models.topic_mastery import (
    INSUFFICIENT_EVIDENCE, LEARNING, MASTERY_CATEGORIES, NOT_ASSESSED, TopicMastery,
)
from app.services.academic_context_service import course_context, describe_context
from app.services import student_links as links
from app.services.student_notification_service import refresh as refresh_notifications
from app.services.student_profile_service import enrolled_courses, get_profile
from app.services.syllabus_alignment_service import active_version
from app.services.topic_mastery_service import (
    MasteryThresholds, estimated_retention, review_state,
)

logger = logging.getLogger(__name__)

RECENT_LIMIT = 5
WEAK_LIMIT = 6
UPCOMING_HORIZON_DAYS = 30
# How long something said without a date stays on the home page. After a fortnight
# "bring your lab manual on Monday" is about a Monday that has gone.
ANNOUNCEMENT_DAYS = 14
ANNOUNCEMENT_LIMIT = 5
# The institution switch each suggestion depends on. Suggesting a feature that has
# been turned off sends the student to a page that refuses them.
RECOMMENDATION_FEATURE = {
    "review": "mastery", "practise": "practice_exams",
    "flashcards": "flashcards", "replan": "study_planner",
}
WEAK_CATEGORIES = (LEARNING, INSUFFICIENT_EVIDENCE)


def dashboard(db, user, *, today: date | None = None) -> dict:
    """Everything the home screen shows, for the authenticated student only."""
    now = datetime.now(UTC)
    today = today or now.date()
    thresholds = MasteryThresholds.from_settings()
    profile = get_profile(db, user)
    courses = enrolled_courses(db, user)
    course_ids = [course.id for course in courses]
    enabled = features.features_for_user(db, user)
    told = (announcements(db, course_ids, today)
            if enabled.get("announcements", True) else [])

    return {
        "generated_at": now,
        "student": {
            "user_id": user.id, "full_name": user.full_name, "role": user.role,
            "academic_context": describe_context(
                db.get(AcademicContext, profile.academic_context_id)
                if profile.academic_context_id else None),
        },
        "courses": [
            {"course_id": course.id, "name": course.name, "code": course.code,
             "academic_context": describe_context(course_context(db, course))}
            for course in courses
        ],
        "continue_learning": continue_learning(db, user, course_ids),
        "today": today_plan(db, user, course_ids, today),
        "progress": progress_summary(db, user, course_ids, thresholds, now),
        "weak_topics": weak_topics(db, user, course_ids, thresholds, now),
        "announcements": told,
        "upcoming": with_announced(upcoming(db, user, course_ids, today), told, today),
        "recommendations": recommendations(
            db, user, course_ids, thresholds, now, today, enabled),
        "notifications": notification_summary(db, user),
    }


def continue_learning(db, user, course_ids) -> dict:
    """The newest material in the student's courses, plus their own last practice set.

    These two halves are not the same kind of fact, and the interface must not present
    them as one. The practice set is genuine personal history — it is filtered by
    `user_id`. The notes are not: they are ordered by when the *teacher* last edited
    them, because nothing in this system records which notes a student has opened.

    This was previously documented as "what the student last had open", and the home
    screen offered it as somewhere to pick back up. For a student who had never opened
    anything it still listed four notes, which is precisely the fabricated personal
    analytics this project refuses elsewhere. The data is useful — "what is new in your
    courses" is worth a panel — so the data stayed and the claim was corrected.

    Answering "what have I not read yet" honestly needs per-student view records, which
    would be a new table rather than a reinterpretation of this one.
    """
    if not course_ids:
        return {"notes": [], "practice": None, "has_history": False,
                "notes_are_personal": False}
    # Approved notes only, whoever asks: a teacher sees this page as "Student
    # view", and offering them a draft as the newest lecture misstates it.
    note_query = (select(Note, Lecture, Course)
                  .join(Lecture, Lecture.id == Note.lecture_id)
                  .join(Course, Course.id == Lecture.course_id)
                  .where(Lecture.course_id.in_(course_ids),
                         Note.status == NoteStatus.APPROVED))
    notes = [
        {"note_id": note.id, "title": note.title or lecture.title,
         "lecture_id": lecture.id, "lecture_title": lecture.title,
         "course_id": course.id, "course_name": course.name,
         "updated_at": note.updated_at,
         "link": links.note(note.id)}
        for note, lecture, course in db.execute(
            note_query.order_by(Note.updated_at.desc(), Note.id).limit(RECENT_LIMIT)
        ).all()
    ]
    exam = db.scalar(select(PracticeExam).where(
        PracticeExam.user_id == user.id, PracticeExam.course_id.in_(course_ids),
    ).order_by(PracticeExam.created_at.desc(), PracticeExam.id).limit(1))
    practice = None
    if exam is not None:
        graded = exam.result is not None
        practice = {
            "exam_id": exam.id, "course_id": exam.course_id,
            "difficulty": exam.difficulty, "questions": len(exam.questions or ()),
            "created_at": exam.created_at, "submitted": graded,
            "score": (exam.result or {}).get("score") if graded else None,
            "link": links.course_tab(exam.course_id, "practice"),
        }
    return {
        "notes": notes,
        "practice": practice,
        # Only the practice set is this student's own history. Notes being present
        # says a teacher has published something, not that anyone has read it.
        "has_history": practice is not None,
        "has_material": bool(notes),
        "notes_are_personal": False,
    }


def today_plan(db, user, course_ids, today: date) -> dict:
    """Planned study for today, plus the cards the scheduler says are due."""
    if not course_ids:
        return {"sessions": [], "planned_minutes": 0, "completed_minutes": 0,
                "due_flashcards": 0, "due_reviews": 0, "has_plan": False}
    sessions = db.execute(
        select(StudySession, StudyGoal, Course)
        .join(StudyGoal, StudyGoal.id == StudySession.goal_id)
        .join(Course, Course.id == StudyGoal.course_id)
        .where(StudyGoal.user_id == user.id, StudyGoal.course_id.in_(course_ids),
               StudySession.study_date == today,
               StudySession.status != "rescheduled")
        .order_by(StudySession.created_at, StudySession.id)
    ).all()
    now = datetime.now(UTC)
    due_cards = db.scalar(select(func.count()).select_from(Flashcard).where(
        Flashcard.user_id == user.id, Flashcard.course_id.in_(course_ids),
        Flashcard.due_at <= now)) or 0
    due_reviews = db.scalar(select(func.count()).select_from(TopicMastery).where(
        TopicMastery.user_id == user.id, TopicMastery.course_id.in_(course_ids),
        TopicMastery.next_review_at.is_not(None),
        TopicMastery.next_review_at <= now)) or 0
    items = [
        {"session_id": session.id, "goal_id": goal.id, "goal_title": goal.title,
         "course_id": goal.course_id, "course_name": course.name,
         "title": session.title, "minutes": session.minutes,
         "status": session.status, "topic_id": session.topic_id,
         # A planned session is the student's own commitment; a recommendation is ours.
         "source": "plan"}
        for session, goal, course in sessions
    ]
    return {
        "sessions": items,
        "planned_minutes": sum(item["minutes"] for item in items),
        "completed_minutes": sum(item["minutes"] for item in items
                                 if item["status"] == "completed"),
        "due_flashcards": due_cards, "due_reviews": due_reviews,
        "has_plan": bool(items),
    }


def progress_summary(db, user, course_ids, thresholds, now) -> dict:
    """Mastery and teaching coverage per course, as two separate readings.

    Mastery comes from the stored `topic_mastery` rows, which are a materialisation of
    the student's graded answers. Coverage comes from the syllabus alignment record. They
    are reported next to each other and never combined.
    """
    if not course_ids:
        return {"courses": [], "totals": empty_totals(), "has_evidence": False}
    rows = list(db.scalars(select(TopicMastery).where(
        TopicMastery.user_id == user.id, TopicMastery.course_id.in_(course_ids))))
    active = {course_id: active_version(db, course_id) for course_id in course_ids}
    scoped = [row for row in rows
              if row.syllabus_document_id == active.get(row.course_id)]
    by_course: dict[UUID, list[TopicMastery]] = {}
    for row in scoped:
        by_course.setdefault(row.course_id, []).append(row)

    topic_counts = dict(db.execute(
        select(SyllabusTopic.course_id, func.count(SyllabusTopic.id))
        .where(SyllabusTopic.course_id.in_(course_ids))
        .group_by(SyllabusTopic.course_id)).all())

    courses = []
    for course in db.scalars(select(Course).where(Course.id.in_(course_ids))
                             .order_by(Course.name, Course.id)):
        owned = by_course.get(course.id, [])
        counts = Counter(row.category for row in owned)
        assessed = [row for row in owned if row.attempts]
        courses.append({
            "course_id": course.id, "name": course.name, "code": course.code,
            "syllabus_topics": topic_counts.get(course.id, 0),
            "mastery": {
                "assessed_topics": len(assessed),
                "categories": {name: counts[name] for name in MASTERY_CATEGORIES},
                "average_estimated_mastery": (
                    round(sum(row.estimated_mastery for row in assessed)
                          / len(assessed), 4) if assessed else None),
                "average_confidence": (
                    round(sum(row.confidence for row in assessed) / len(assessed), 4)
                    if assessed else None),
                "due_for_review": sum(
                    1 for row in assessed
                    if review_state(row, now, thresholds)["due_for_review"]),
            },
        })
    assessed_all = [row for row in scoped if row.attempts]
    return {
        "courses": courses,
        "totals": {
            "courses": len(course_ids),
            "assessed_topics": len(assessed_all),
            "syllabus_topics": sum(topic_counts.values()),
            "average_estimated_mastery": (
                round(sum(row.estimated_mastery for row in assessed_all)
                      / len(assessed_all), 4) if assessed_all else None),
            "attempts": sum(row.attempts for row in assessed_all),
        },
        # Said plainly, so the screen can explain an empty state instead of showing 0%.
        "has_evidence": bool(assessed_all),
    }


def empty_totals() -> dict:
    return {"courses": 0, "assessed_topics": 0, "syllabus_topics": 0,
            "average_estimated_mastery": None, "attempts": 0}


def weak_topics(db, user, course_ids, thresholds, now) -> list[dict]:
    """Topics the student's own answers show they are struggling with.

    Only topics with evidence appear here. A topic nobody has assessed is not weak, and
    putting it in this list would say something the data does not support.
    """
    if not course_ids:
        return []
    rows = list(db.scalars(select(TopicMastery).where(
        TopicMastery.user_id == user.id, TopicMastery.course_id.in_(course_ids),
        TopicMastery.attempts > 0,
        TopicMastery.category.in_(WEAK_CATEGORIES),
    )))
    titles = dict(db.execute(select(SyllabusTopic.id, SyllabusTopic.title).where(
        SyllabusTopic.id.in_([row.topic_id for row in rows]))).all()) if rows else {}
    names = dict(db.execute(select(Course.id, Course.name).where(
        Course.id.in_(course_ids))).all())
    items = []
    for row in rows:
        state = review_state(row, now, thresholds)
        reasons = [f"{row.correct} of {row.attempts} answers correct, "
                   f"across {row.distinct_questions} distinct question"
                   f"{'' if row.distinct_questions == 1 else 's'}."]
        if row.category == INSUFFICIENT_EVIDENCE:
            reasons.append(
                f"Fewer than {thresholds.min_distinct_questions} distinct questions, so "
                "no level is claimed yet.")
        if state["due_for_review"] and state["estimated_retention"] is not None:
            reasons.append("Estimated retention has fallen since you last showed this.")
        items.append({
            "topic_id": row.topic_id, "title": titles.get(row.topic_id, "Topic"),
            "course_id": row.course_id, "course_name": names.get(row.course_id),
            "category": row.category,
            "estimated_mastery": round(row.estimated_mastery, 4),
            "confidence": round(row.confidence, 4),
            "incorrect": row.incorrect, "attempts": row.attempts,
            "estimated_retention": state["estimated_retention"],
            "due_for_review": state["due_for_review"],
            "reasons": reasons,
            "action": {"label": "Practise this topic",
                       "link": links.practice(row.course_id, row.topic_id)},
        })
    items.sort(key=lambda item: (item["estimated_mastery"], -item["incorrect"],
                                 item["title"]))
    return items[:WEAK_LIMIT]


def upcoming(db, user, course_ids, today: date) -> list[dict]:
    """Dated commitments the student entered. Nothing is inferred or invented."""
    if not course_ids:
        return []
    horizon = today + timedelta(days=UPCOMING_HORIZON_DAYS)
    rows = db.execute(
        select(StudyGoal, Course)
        .join(Course, Course.id == StudyGoal.course_id)
        .where(StudyGoal.user_id == user.id, StudyGoal.course_id.in_(course_ids),
               StudyGoal.deadline >= today, StudyGoal.deadline <= horizon)
        .order_by(StudyGoal.deadline, StudyGoal.id).limit(10)
    ).all()
    return [
        {"goal_id": goal.id, "title": goal.title, "kind": goal.kind,
         "deadline": goal.deadline, "days_remaining": (goal.deadline - today).days,
         "course_id": goal.course_id, "course_name": course.name,
         "link": links.planner(goal.course_id)}
        for goal, course in rows
    ]


def announcements(db, course_ids, today: date) -> list[dict]:
    """What the student's teachers have told their classes and is still current.

    The course page showed these and the home page did not, so a student could open
    the app the night before a test and be told to "add an exam date". Only published
    ones: nothing a teacher has not approved reaches a student. Something with a date
    stays until that day has passed; something without one stays for a fortnight.
    """
    if not course_ids:
        return []
    since = datetime.combine(today - timedelta(days=ANNOUNCEMENT_DAYS),
                             datetime.min.time(), tzinfo=UTC)
    rows = db.execute(
        select(Announcement, Course)
        .join(Course, Course.id == Announcement.course_id)
        .where(Announcement.course_id.in_(course_ids),
               Announcement.status == STATUS_PUBLISHED,
               or_(Announcement.happens_on >= today,
                   and_(Announcement.happens_on.is_(None),
                        Announcement.approved_at >= since)))
        .order_by(Announcement.happens_on.asc().nulls_last(),
                  Announcement.approved_at.desc())
        .limit(ANNOUNCEMENT_LIMIT)
    ).all()
    return [
        {"id": row.id, "kind": row.kind, "text": row.text, "source": row.source,
         "happens_on": row.happens_on,
         "days_remaining": (row.happens_on - today).days if row.happens_on else None,
         "course_id": course.id, "course_name": course.name,
         "link": links.course(course.id)}
        for row, course in rows
    ]


def with_announced(goals: list[dict], told: list[dict], today: date) -> list[dict]:
    """The student's own deadlines, with the tests and deadlines a teacher dated."""
    announced = [
        {"goal_id": None, "title": item["text"], "kind": item["kind"],
         "deadline": item["happens_on"], "days_remaining": item["days_remaining"],
         "course_id": item["course_id"], "course_name": item["course_name"],
         "link": links.course_tab(item["course_id"], "revision")}
        for item in told
        if item["happens_on"] and item["kind"] in (KIND_TEST, KIND_DEADLINE)
    ]
    return sorted([*goals, *announced], key=lambda item: item["deadline"])


def recommendations(db, user, course_ids, thresholds, now, today,
                    enabled: dict[str, bool] | None = None) -> list[dict]:
    """What to do next, each line traceable to a fact already recorded.

    Built from the same readings the rest of the dashboard shows, in a fixed order of
    urgency, and capped so the screen stays a suggestion rather than a backlog.
    """
    if not course_ids:
        return [{
            "kind": "enrol", "title": "You are not in any course yet",
            "reason": "Audaxity works from the courses you are enrolled in.",
            "link": links.courses(), "priority": 1.0,
        }]
    items = []
    due_reviews = list(db.scalars(select(TopicMastery).where(
        TopicMastery.user_id == user.id, TopicMastery.course_id.in_(course_ids),
        TopicMastery.attempts > 0, TopicMastery.next_review_at.is_not(None),
        TopicMastery.next_review_at <= now,
    ).order_by(TopicMastery.next_review_at).limit(3)))
    titles = dict(db.execute(select(SyllabusTopic.id, SyllabusTopic.title).where(
        SyllabusTopic.id.in_([row.topic_id for row in due_reviews]))).all()) if due_reviews else {}
    for row in due_reviews:
        retention = estimated_retention(row, now)
        items.append({
            "kind": "review",
            "title": f"Revise {titles.get(row.topic_id, 'a topic')}",
            "reason": (f"You demonstrated {round(row.demonstrated_mastery * 100)}% here, "
                       f"and estimated retention is now "
                       f"{round((retention or 0) * 100)}%."),
            "link": links.topic(row.course_id, row.topic_id),
            "priority": 90.0,
        })

    for weak in weak_topics(db, user, course_ids, thresholds, now)[:3]:
        items.append({
            "kind": "practise",
            "title": f"Practise {weak['title']}",
            "reason": " ".join(weak["reasons"]),
            "link": weak["action"]["link"], "priority": 70.0,
        })

    due = db.execute(select(Flashcard.course_id, func.count()).where(
        Flashcard.user_id == user.id, Flashcard.course_id.in_(course_ids),
        Flashcard.due_at <= now).group_by(Flashcard.course_id)).all()
    cards = sum(count for _, count in due)
    if cards:
        items.append({
            "kind": "flashcards",
            "title": f"{cards} flashcard{'' if cards == 1 else 's'} due",
            "reason": "The scheduler says these are at the point where review helps most.",
            # Cards live inside a course, so this opens the one with most waiting. It
            # used to open the understanding page, which has no cards on it.
            "link": links.flashcards(max(due, key=lambda row: row[1])[0]),
            "priority": 60.0,
        })

    pending = db.scalar(select(func.count()).select_from(StudySession)
                        .join(StudyGoal, StudyGoal.id == StudySession.goal_id)
                        .where(StudyGoal.user_id == user.id,
                               StudyGoal.course_id.in_(course_ids),
                               StudySession.study_date < today,
                               StudySession.status == "planned")) or 0
    if pending:
        items.append({
            "kind": "replan",
            "title": f"{pending} planned session{'' if pending == 1 else 's'} went by",
            "reason": "Your plan can be recalculated around the time you have left.",
            "link": links.courses(), "priority": 50.0,
        })

    if enabled is not None:
        items = [item for item in items
                 if enabled.get(RECOMMENDATION_FEATURE.get(item["kind"], ""), True)]

    if not items:
        unassessed = db.scalar(select(func.count()).select_from(TopicMastery).where(
            TopicMastery.user_id == user.id, TopicMastery.course_id.in_(course_ids)))
        items.append({
            "kind": "start",
            "title": "Nothing is waiting for you",
            "reason": ("Everything you have practised is on track."
                       if unassessed else
                       "Answer some practice questions and this will start describing "
                       "what you understand."),
            "link": links.courses(), "priority": 1.0,
        })
    items.sort(key=lambda item: (-item["priority"], item["title"]))
    return items[:6]


def notification_summary(db, user) -> dict:
    refresh_notifications(db, user)
    unread = db.scalar(select(func.count()).select_from(StudentNotification).where(
        StudentNotification.user_id == user.id,
        StudentNotification.read_at.is_(None))) or 0
    latest = list(db.scalars(select(StudentNotification).where(
        StudentNotification.user_id == user.id,
    ).order_by(StudentNotification.created_at.desc(),
               StudentNotification.id).limit(3)))
    return {
        "unread": unread,
        "latest": [
            {"id": row.id, "kind": row.kind, "title": row.title, "body": row.body,
             "link": row.link, "created_at": row.created_at,
             "read": row.read_at is not None}
            for row in latest
        ],
    }
