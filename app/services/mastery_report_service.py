"""Reading the mastery model: a student's own view, and a teacher's aggregate view.

Coverage and mastery travel together through this module and are never combined. Each
response carries a `teaching` block and a `mastery` block, and a topic carries both its
`coverage_status` and its `category`. Teaching never raises mastery; a topic nobody has
been asked about is `not_assessed`, which sits apart from every weak category.

Every recommendation names resources that exist for this student and that this student is
allowed to open: lectures whose notes are approved, their own flashcards, their own
uploaded papers, and topics the current syllabus version still contains.
"""
from collections import Counter, defaultdict
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select

from app.ai.syllabus.alignment import topic_scope
from app.core.constants import UserRole
from app.models.flashcard import Flashcard
from app.models.practice_exam import PracticeExam
from app.models.question_paper import QuestionPaper
from app.models.syllabus import SyllabusTopic
from app.models.topic_mastery import (
    DEVELOPING, INSUFFICIENT_EVIDENCE, LEARNING, MASTERY_CATEGORIES, NOT_ASSESSED,
    PROFICIENT, STRONG, TopicMastery,
)
from app.services.question_mapping_service import (
    PRACTICE_EXAM, exam_submitted_at, mappings_for_exams,
    student_mapping_coverage,
)
from app.services.syllabus_alignment_service import active_version
from app.services.syllabus_continuity_service import TopicContinuity, parse_topic_id
from app.services.syllabus_coverage_service import course_progress
from app.services.topic_mastery_service import (
    CATEGORY_ORDER, MasteryThresholds, mastery_rows, recompute_course_mastery,
    review_state,
)

TAUGHT_STATUSES = frozenset({"covered", "partially_covered"})
WEAK_CATEGORIES = (LEARNING, DEVELOPING)
TEACHING_KEYS = ("total_topics", "covered", "partially_covered", "mentioned",
                 "not_covered", "coverage_percentage")
# Below this many assessed students a per-topic aggregate is withheld, because a cohort
# of one is that one student's record wearing an average's clothes.
MIN_COHORT = 3


def empty_row(user_id, course_id, document_id, topic_id) -> TopicMastery:
    """A topic with no evidence, so the absence is reported rather than guessed at."""
    return TopicMastery(
        user_id=user_id, course_id=course_id, syllabus_document_id=document_id,
        topic_id=topic_id, attempts=0, correct=0, incorrect=0, distinct_questions=0,
        weighted_credit=0.0, weighted_total=0.0, estimated_mastery=0.0, confidence=0.0,
        category=NOT_ASSESSED, demonstrated_mastery=0.0, ease=250, repetitions=0,
        interval_days=0,
        evidence={"explanation": ["No question authoritatively about this topic has "
                                  "been answered, so nothing is claimed about it."]},
    )


def describe_topic(row: TopicMastery, topic: dict, unit: dict, now, thresholds) -> dict:
    assessed = row.attempts > 0
    evidence = dict(row.evidence or {})
    return {
        "topic_id": topic["id"], "title": topic["title"], "number": topic.get("number"),
        "unit_id": unit.get("id"), "unit_title": unit.get("title"),
        "category": row.category,
        "estimated_mastery": round(row.estimated_mastery, 4) if assessed else None,
        "confidence": round(row.confidence, 4),
        "attempts": row.attempts, "correct": row.correct, "incorrect": row.incorrect,
        "distinct_questions": row.distinct_questions,
        "demonstrated_mastery": (round(row.demonstrated_mastery, 4)
                                 if row.demonstrated_at else None),
        "demonstrated_at": row.demonstrated_at,
        "first_attempt_at": row.first_attempt_at, "last_attempt_at": row.last_attempt_at,
        **review_state(row, now, thresholds),
        "coverage_status": topic["status"],
        "taught": topic["status"] in TAUGHT_STATUSES,
        "includes_superseded_work": bool(evidence.get("includes_superseded_work")),
        "evidence": evidence,
    }


def summarize(topics: list[dict]) -> dict:
    counts = Counter(topic["category"] for topic in topics)
    assessed = [topic for topic in topics if topic["attempts"]]
    return {
        "total_topics": len(topics), "assessed_topics": len(assessed),
        "categories": {name: counts[name] for name in MASTERY_CATEGORIES},
        "average_estimated_mastery": (
            round(sum(topic["estimated_mastery"] for topic in assessed) / len(assessed), 4)
            if assessed else None),
        "average_confidence": (
            round(sum(topic["confidence"] for topic in assessed) / len(assessed), 4)
            if assessed else None),
        "attempts": sum(topic["attempts"] for topic in topics),
        "correct": sum(topic["correct"] for topic in topics),
        "distinct_questions": sum(topic["distinct_questions"] for topic in topics),
        "due_for_review": sum(1 for topic in topics if topic["due_for_review"]),
    }


def mastery_overview(db, user, course_id: UUID, document_id, *, refresh=True) -> dict:
    """This student's mastery for one syllabus version, beside the teaching record."""
    now = datetime.now(UTC)
    thresholds = MasteryThresholds.from_settings()
    unattributed = 0
    if refresh:
        outcome = recompute_course_mastery(db, user.id, course_id, document_id, now=now)
        unattributed = outcome["unattributed_attempts"]
    teaching = course_progress(db, course_id, document_id, user)
    rows = mastery_rows(db, user.id, course_id, document_id)
    units = []
    for unit in teaching["units"]:
        topics = [
            describe_topic(rows.get(topic["id"]) or empty_row(
                user.id, course_id, document_id, topic["id"]), topic, unit, now,
                thresholds)
            for topic in unit["topics"]
        ]
        units.append({"unit_id": unit["id"], "title": unit["title"],
                      "teaching": {key: unit[key] for key in TEACHING_KEYS},
                      "mastery": summarize(topics), "topics": topics})
    everything = [topic for unit in units for topic in unit["topics"]]
    return {
        "course_id": course_id, "syllabus_document_id": document_id, "computed_at": now,
        "teaching": {key: teaching[key] for key in TEACHING_KEYS},
        "mastery": summarize(everything),
        "evidence_coverage": student_mapping_coverage(db, user.id, course_id),
        "unattributed_attempts": unattributed,
        "thresholds": thresholds.as_dict(), "units": units,
    }


def topic_attempt_history(db, user_id: UUID, course_id: UUID, topic_ids) -> list[dict]:
    """The graded answers behind a topic's numbers, read from where they already live."""
    wanted = set(topic_ids)
    exams = list(db.scalars(select(PracticeExam).where(
        PracticeExam.user_id == user_id, PracticeExam.course_id == course_id,
        PracticeExam.result.is_not(None),
    )))
    mappings = mappings_for_exams(db, (exam.id for exam in exams))
    history = []
    for exam in exams:
        for index, answer in enumerate((exam.result or {}).get("feedback") or []):
            if index >= len(exam.questions or ()) or (answer or {}).get("choice") is None:
                continue
            mapping = mappings.get((PRACTICE_EXAM, exam.id, index))
            if mapping is None or mapping.status != "authoritative":
                continue
            if mapping.topic_id not in wanted:
                continue
            history.append({
                "source_kind": PRACTICE_EXAM, "source_id": exam.id,
                "question_index": index,
                "prompt": (exam.questions[index] or {}).get("prompt", ""),
                "difficulty": exam.difficulty, "correct": bool(answer.get("correct")),
                "answered_at": exam_submitted_at(exam), "provenance": mapping.provenance,
            })
    history.sort(key=lambda item: (item["answered_at"], str(item["source_id"]),
                                   item["question_index"]), reverse=True)
    return history


# --- Recommendations ------------------------------------------------------------------

class ResourceIndex:
    """What this student can actually open, per topic of the chosen version."""

    def __init__(self, db, user, course_id: UUID, document_id, teaching: dict):
        self.continuity = TopicContinuity(db, course_id, document_id)
        self.lectures = {}
        for unit in teaching["units"]:
            for topic in unit["topics"]:
                # `course_progress` already restricts a student to lectures whose notes
                # are approved, so anything here is something they may open.
                self.lectures[topic["id"]] = [item["lecture_id"]
                                              for item in topic.get("history", ())]
        self.cards = defaultdict(int)
        self.overdue_cards = defaultdict(int)
        now = datetime.now(UTC)
        for topic_id, due_at in db.execute(select(Flashcard.topic_id, Flashcard.due_at)
                                           .where(Flashcard.user_id == user.id,
                                                  Flashcard.course_id == course_id,
                                                  Flashcard.topic_id.is_not(None))):
            _, current = self.continuity.resolve(topic_id)
            if current is None:
                continue
            self.cards[current] += 1
            if due_at is not None and due_at <= now:
                self.overdue_cards[current] += 1
        self.paper_questions = defaultdict(int)
        for questions in db.scalars(select(QuestionPaper.questions).where(
            QuestionPaper.user_id == user.id, QuestionPaper.course_id == course_id,
        )):
            for question in questions or ():
                topic_id = parse_topic_id((question or {}).get("topic_id"))
                if topic_id is None:
                    continue
                _, current = self.continuity.resolve(topic_id)
                if current is not None:
                    self.paper_questions[current] += 1
        # New practice and new flashcards can only be made from the active version.
        self.quizzable = set(db.scalars(
            topic_scope(course_id, active_version(db, course_id))
            .with_only_columns(SyllabusTopic.id)))


def recommended_actions(topic: dict, resources: ResourceIndex) -> list[dict]:
    """Actions that point at something that exists, each with why it is offered."""
    topic_id = topic["topic_id"]
    actions = []
    if topic_id in resources.quizzable:
        actions.append({
            "action": "practice_quiz", "label": "Practise this topic", "topic_id": topic_id,
            "available": True, "count": None,
            "reason": ("It is on the current syllabus, so a new practice set can be "
                       "generated for it."),
        })
    cards = resources.cards.get(topic_id, 0)
    overdue = resources.overdue_cards.get(topic_id, 0)
    if overdue:
        actions.append({
            "action": "flashcards", "label": "Review your flashcards",
            "topic_id": topic_id, "available": True, "count": overdue,
            "reason": f"{overdue} of your flashcards for this topic "
                      f"{'is' if overdue == 1 else 'are'} due.",
        })
    elif cards:
        actions.append({
            "action": "flashcards", "label": "Go through your flashcards",
            "topic_id": topic_id, "available": True, "count": cards,
            "reason": f"You have {cards} flashcard{'' if cards == 1 else 's'} saved for "
                      "this topic.",
        })
    lectures = resources.lectures.get(topic_id, [])
    if lectures and topic["taught"]:
        actions.append({
            "action": "review_notes", "label": "Reread the lecture notes",
            "topic_id": topic_id, "available": True, "count": len(lectures),
            "reason": f"{len(lectures)} published lecture"
                      f"{'' if len(lectures) == 1 else 's'} covered this topic.",
        })
    papers = resources.paper_questions.get(topic_id, 0)
    if papers:
        actions.append({
            "action": "past_papers", "label": "Look at past paper questions",
            "topic_id": topic_id, "available": True, "count": papers,
            "reason": f"{papers} question{'' if papers == 1 else 's'} in the papers you "
                      "uploaded are about this topic.",
        })
    return actions


def recommendation_reasons(topic: dict, thresholds: MasteryThresholds) -> list[str]:
    """Statements of what was observed. Nothing here asserts difficulty or importance."""
    reasons = []
    category = topic["category"]
    attempts, distinct = topic["attempts"], topic["distinct_questions"]
    if category == NOT_ASSESSED:
        reasons.append("You have not answered a question about this topic yet, so there "
                       "is nothing to go on." if not topic["taught"] else
                       "Lectures covered this topic, but you have not been assessed on "
                       "it. Teaching is not evidence of understanding.")
    elif category == INSUFFICIENT_EVIDENCE:
        reasons.append(f"Only {distinct} distinct question"
                       f"{'' if distinct == 1 else 's'} so far, below the "
                       f"{thresholds.min_distinct_questions} needed before any level is "
                       "claimed.")
    else:
        reasons.append(f"{topic['correct']} of {attempts} answers correct, "
                       f"across {distinct} distinct question"
                       f"{'' if distinct == 1 else 's'}.")
    if topic["incorrect"]:
        reasons.append(f"{topic['incorrect']} answer"
                       f"{'' if topic['incorrect'] == 1 else 's'} wrong.")
    retention = topic["estimated_retention"]
    if retention is not None and topic["due_for_review"]:
        reasons.append(f"Estimated retention is down to {round(retention * 100)}% of "
                       "what you showed, so this is due for review.")
    if topic["confidence"] < thresholds.strong_confidence and attempts:
        reasons.append(f"Confidence is {round(topic['confidence'] * 100)}%: more distinct "
                       "questions would make this estimate firmer.")
    if topic["coverage_status"] == "partially_covered":
        reasons.append("Lectures covered only part of this topic.")
    if topic["includes_superseded_work"]:
        reasons.append("Includes practice recorded against an earlier syllabus version.")
    return reasons


def priority_of(topic: dict, thresholds: MasteryThresholds) -> float:
    """Rank what to revise. Weak evidence outranks absent evidence, never the reverse."""
    base = {LEARNING: 50.0, DEVELOPING: 32.0, INSUFFICIENT_EVIDENCE: 18.0,
            PROFICIENT: 10.0, STRONG: 4.0, NOT_ASSESSED: 0.0}[topic["category"]]
    if topic["category"] == NOT_ASSESSED:
        # Never practised, but taught, so it is worth a first attempt — below anything
        # the student has actually struggled with.
        base = 14.0 if topic["taught"] else 0.0
    score = base
    retention = topic["estimated_retention"]
    if topic["due_for_review"] and retention is not None:
        score += 20.0 * (1 - retention)
    score += min(topic["incorrect"], 5) * 3.0
    if topic["attempts"]:
        score *= 1 + (1 - topic["confidence"]) * 0.25
    if topic["coverage_status"] == "partially_covered":
        score += 4.0
    return round(score, 2)


def recommend(topic: dict, resources: ResourceIndex, thresholds) -> dict:
    return {
        "topic_id": topic["topic_id"], "title": topic["title"],
        "unit_id": topic["unit_id"], "unit_title": topic["unit_title"],
        "category": topic["category"],
        "estimated_mastery": topic["estimated_mastery"],
        "confidence": topic["confidence"],
        "estimated_retention": topic["estimated_retention"],
        "due_for_review": topic["due_for_review"],
        "priority": priority_of(topic, thresholds),
        "reasons": recommendation_reasons(topic, thresholds),
        "actions": recommended_actions(topic, resources),
    }


def revision_queue(db, user, course_id: UUID, document_id, limit=20) -> dict:
    """What to revise next, in three lists that are never merged into one number."""
    now = datetime.now(UTC)
    thresholds = MasteryThresholds.from_settings()
    overview = mastery_overview(db, user, course_id, document_id)
    teaching = course_progress(db, course_id, document_id, user)
    resources = ResourceIndex(db, user, course_id, document_id, teaching)
    due, weak, unassessed = [], [], []
    for unit in overview["units"]:
        for topic in unit["topics"]:
            entry = recommend(topic, resources, thresholds)
            if topic["category"] == NOT_ASSESSED:
                # Not assessed is not weak. It is listed on its own so it can never be
                # read as a failing score.
                if topic["taught"]:
                    unassessed.append(entry)
            elif topic["due_for_review"]:
                due.append(entry)
            elif topic["category"] in WEAK_CATEGORIES or (
                    topic["category"] == INSUFFICIENT_EVIDENCE):
                weak.append(entry)

    def order(items):
        return sorted(items, key=lambda item: (
            -item["priority"], CATEGORY_ORDER[item["category"]], item["title"],
            str(item["topic_id"])))[:limit]

    return {"course_id": course_id, "syllabus_document_id": document_id,
            "generated_at": now, "due_now": order(due), "weak": order(weak),
            "not_assessed": order(unassessed)}


def topic_detail(db, user, course_id: UUID, document_id, topic_id: UUID) -> dict:
    """One topic in full, with the answers the estimate came from."""
    overview = mastery_overview(db, user, course_id, document_id)
    found = None
    for unit in overview["units"]:
        for topic in unit["topics"]:
            if topic["topic_id"] == topic_id:
                found = topic
                break
    if found is None:
        from fastapi import HTTPException
        raise HTTPException(404, "Topic not found in this syllabus version")
    thresholds = MasteryThresholds.from_settings()
    teaching = course_progress(db, course_id, document_id, user)
    resources = ResourceIndex(db, user, course_id, document_id, teaching)
    continuity = TopicContinuity(db, course_id, document_id)
    description = db.scalar(select(SyllabusTopic.description)
                            .where(SyllabusTopic.id == topic_id))
    return {
        **found, "course_id": course_id, "syllabus_document_id": document_id,
        "description": description,
        "attempt_history": topic_attempt_history(db, user.id, course_id,
                                                 continuity.equivalents(topic_id)),
        "recommendations": [recommend(found, resources, thresholds)],
    }


# --- Teacher aggregates ---------------------------------------------------------------

def cohort_insights(db, course, document_id, *, minimum=MIN_COHORT) -> dict:
    """Per-topic aggregates across the enrolled students of one course.

    Counts only. No student is named, no per-student row is returned, and a topic with
    fewer than `minimum` assessed students is withheld rather than averaged, because an
    average over one student is that student's record. The sample size is always shown,
    so a number is never read as representing more students than it does.
    """
    now = datetime.now(UTC)
    students = [student.id for student in course.students
                if getattr(student, "role", UserRole.STUDENT) == UserRole.STUDENT]
    teacher = type("Viewer", (), {"role": UserRole.TEACHER, "id": course.teacher_id})()
    teaching = course_progress(db, course.id, document_id, teacher)

    query = select(TopicMastery).where(TopicMastery.course_id == course.id,
                                       TopicMastery.user_id.in_(students or [None]))
    query = (query.where(TopicMastery.syllabus_document_id.is_(None))
             if document_id is None
             else query.where(TopicMastery.syllabus_document_id == document_id))
    per_topic = defaultdict(list)
    for row in db.scalars(query):
        per_topic[row.topic_id].append(row)

    topics = []
    for unit in teaching["units"]:
        for topic in unit["topics"]:
            rows = [row for row in per_topic.get(topic["id"], []) if row.attempts]
            counts = Counter(row.category for row in rows)
            counts[NOT_ASSESSED] = max(0, len(students) - len(rows))
            reportable = len(rows) >= minimum
            topics.append({
                "topic_id": topic["id"], "title": topic["title"],
                "unit_id": unit["id"], "unit_title": unit["title"],
                "coverage_status": topic["status"],
                "taught": topic["status"] in TAUGHT_STATUSES,
                "students_enrolled": len(students),
                "students_assessed": len(rows), "sample_size": len(rows),
                "average_estimated_mastery": (
                    round(sum(row.estimated_mastery for row in rows) / len(rows), 4)
                    if reportable else None),
                "average_confidence": (
                    round(sum(row.confidence for row in rows) / len(rows), 4)
                    if reportable else None),
                "categories": ({name: counts[name] for name in MASTERY_CATEGORIES}
                               if reportable else
                               {name: 0 for name in MASTERY_CATEGORIES}),
                "attempts": sum(row.attempts for row in rows) if reportable else 0,
                "reportable": reportable,
                "note": (None if reportable else
                         f"{len(rows)} student"
                         f"{'' if len(rows) == 1 else 's'} assessed, fewer than the "
                         f"{minimum} needed to report an aggregate."),
            })
    return {"course_id": course.id, "syllabus_document_id": document_id,
            "generated_at": now, "students_enrolled": len(students),
            "minimum_sample_size": minimum,
            "teaching": {key: teaching[key] for key in TEACHING_KEYS},
            "topics": topics}
