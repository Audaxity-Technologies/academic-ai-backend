"""Student mastery, reported beside lecture coverage and never derived from it.

Lecture coverage says whether a syllabus topic was taught. Mastery says whether this
student has demonstrated understanding of it through their own practice. The two are
calculated from different sources and reported as separate metrics: a topic taught in
every lecture stays `unassessed` until the student answers something about it.
"""
from collections import Counter, defaultdict
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select

from app.models.flashcard import Flashcard, FlashcardReview
from app.models.practice_exam import PracticeExam
from app.models.question_paper import QuestionPaper
from app.models.study_plan import StudyGoal
from app.services.practice_grading import is_scored, was_answered, was_correct
from app.services.syllabus_continuity_service import (
    SUPERSEDED, TopicContinuity, parse_topic_id,
)
from app.services.syllabus_coverage_service import course_progress

MASTERED = "mastered"
DEVELOPING = "developing"
STRUGGLING = "struggling"
UNASSESSED = "unassessed"
MASTERY_LEVELS = (MASTERED, DEVELOPING, STRUGGLING, UNASSESSED)

# Evidence thresholds. A high score on one or two answers is not mastery.
MASTERY_MIN_ATTEMPTS = 3
MASTERY_SCORE = 0.8
STRUGGLING_SCORE = 0.5

TAUGHT_STATUSES = frozenset({"covered", "partially_covered"})

SIGNAL_KEYS = (
    "answered", "correct", "incorrect", "unanswered", "reviews", "successful_recalls",
    "lapses", "cards", "overdue_cards", "paper_questions",
    # Practised but never marked, so outside the mastery arithmetic entirely.
    "open_responses",
)


def empty_signals():
    return {**dict.fromkeys(SIGNAL_KEYS, 0), "includes_superseded": False}


def mastery_level(signals) -> tuple[str, float | None]:
    """Grade a topic from the student's own answers and recalls only."""
    attempts = signals["answered"] + signals["reviews"]
    if attempts == 0:
        return UNASSESSED, None
    score = (signals["correct"] + signals["successful_recalls"]) / attempts
    if score < STRUGGLING_SCORE:
        level = STRUGGLING
    elif score < MASTERY_SCORE or attempts < MASTERY_MIN_ATTEMPTS:
        level = DEVELOPING
    else:
        level = MASTERED
    return level, round(score, 3)


def topic_signals(db, user_id: UUID, course_id: UUID, document_id):
    """Collect the student's activity per topic of the chosen syllabus version.

    Work recorded against a superseded version is counted towards the topic it became,
    so changing the syllabus does not silently discard a student's history.
    """
    continuity = TopicContinuity(db, course_id, document_id)
    signals = defaultdict(empty_signals)

    def bucket(raw):
        topic_id = parse_topic_id(raw)
        if topic_id is None:
            return None
        status, current = continuity.resolve(topic_id)
        if current is None:
            return None
        item = signals[current]
        if status == SUPERSEDED:
            item["includes_superseded"] = True
        return item

    for questions, result in db.execute(select(PracticeExam.questions, PracticeExam.result).where(
        PracticeExam.user_id == user_id, PracticeExam.course_id == course_id,
        PracticeExam.result.is_not(None),
    )):
        feedback = (result or {}).get("feedback") or []
        for question, answer in zip(questions or (), feedback, strict=False):
            item = bucket(question.get("topic_id"))
            if item is None:
                continue
            if not is_scored(answer):
                # An open response: practised, never marked. Counting it as unanswered
                # would understate the work, and counting it as incorrect would be a
                # claim nobody made.
                if was_answered(answer):
                    item["open_responses"] += 1
                continue
            if not was_answered(answer):
                item["unanswered"] += 1
                continue
            item["answered"] += 1
            if was_correct(answer) is True:
                item["correct"] += 1
            else:
                item["incorrect"] += 1

    now = datetime.now(UTC)
    for topic_id, due_at in db.execute(select(Flashcard.topic_id, Flashcard.due_at).where(
        Flashcard.user_id == user_id, Flashcard.course_id == course_id,
        Flashcard.topic_id.is_not(None),
    )):
        item = bucket(topic_id)
        if item is None:
            continue
        item["cards"] += 1
        if due_at <= now:
            item["overdue_cards"] += 1

    for topic_id, rating in db.execute(select(Flashcard.topic_id, FlashcardReview.rating).join(
        Flashcard, Flashcard.id == FlashcardReview.card_id,
    ).where(Flashcard.user_id == user_id, Flashcard.course_id == course_id,
            Flashcard.topic_id.is_not(None))):
        item = bucket(topic_id)
        if item is None:
            continue
        item["reviews"] += 1
        if rating >= 3:
            item["successful_recalls"] += 1
        else:
            item["lapses"] += 1

    for questions in db.scalars(select(QuestionPaper.questions).where(
        QuestionPaper.user_id == user_id, QuestionPaper.course_id == course_id,
    )):
        for question in questions or ():
            item = bucket(question.get("topic_id"))
            if item is not None:
                item["paper_questions"] += 1

    return signals


def next_deadline(db, user_id: UUID, course_id: UUID):
    """The student's nearest upcoming goal for this course, which sets revision urgency."""
    today = datetime.now(UTC).date()
    row = db.execute(select(
        StudyGoal.id, StudyGoal.title, StudyGoal.kind, StudyGoal.deadline,
    ).where(
        StudyGoal.user_id == user_id, StudyGoal.course_id == course_id,
        StudyGoal.deadline >= today,
    ).order_by(StudyGoal.deadline, StudyGoal.id).limit(1)).first()
    if row is None:
        return None
    goal_id, title, kind, deadline = row
    return {"goal_id": goal_id, "title": title, "kind": kind, "deadline": deadline,
            "days_remaining": (deadline - today).days}


def student_progress(db, user, course_id: UUID, document_id):
    """Teaching coverage and student mastery for one syllabus version, side by side."""
    teaching = course_progress(db, course_id, document_id, user)
    signals = topic_signals(db, user.id, course_id, document_id)
    levels = Counter()
    answered = correct = reviews = recalls = 0
    units = []
    for unit in teaching["units"]:
        topics = []
        for topic in unit["topics"]:
            item = signals.get(topic["id"], empty_signals())
            level, score = mastery_level(item)
            levels[level] += 1
            answered += item["answered"]
            correct += item["correct"]
            reviews += item["reviews"]
            recalls += item["successful_recalls"]
            topics.append({
                "topic_id": topic["id"], "title": topic["title"], "number": topic["number"],
                "parent_id": topic["parent_id"],
                "coverage_status": topic["status"],
                "taught": topic["status"] in TAUGHT_STATUSES,
                "coverage_needs_review": topic["needs_review"],
                "mastery_level": level, "mastery_score": score,
                **{key: item[key] for key in SIGNAL_KEYS},
                "includes_superseded_work": item["includes_superseded"],
            })
        units.append({
            "id": unit["id"], "title": unit["title"],
            "teaching": {key: unit[key] for key in (
                "total_topics", "covered", "partially_covered", "mentioned",
                "not_covered", "coverage_percentage",
            )},
            "mastery": mastery_stats(topics),
            "topics": topics,
        })
    total = sum(levels.values())
    return {
        "course_id": course_id, "syllabus_document_id": document_id,
        "teaching": {key: teaching[key] for key in (
            "total_topics", "covered", "partially_covered", "mentioned",
            "not_covered", "coverage_percentage",
        )},
        "mastery": {
            "total_topics": total, **{level: levels[level] for level in MASTERY_LEVELS},
            "assessed_topics": total - levels[UNASSESSED],
            "quiz_accuracy": round(100 * correct / answered, 2) if answered else None,
            "recall_accuracy": round(100 * recalls / reviews, 2) if reviews else None,
            "answered": answered, "reviews": reviews,
        },
        "units": units,
    }


def mastery_stats(topics):
    levels = Counter(topic["mastery_level"] for topic in topics)
    return {"total_topics": len(topics), **{level: levels[level] for level in MASTERY_LEVELS},
            "assessed_topics": len(topics) - levels[UNASSESSED]}


def priority_score(topic, days_remaining):
    """Rank a topic for revision from observed activity, not from assumed difficulty."""
    score = {STRUGGLING: 40.0, DEVELOPING: 25.0}.get(topic["mastery_level"], 0.0)
    if topic["mastery_level"] == UNASSESSED and topic["taught"]:
        score += 12
    score += min(topic["incorrect"], 5) * 4
    score += min(topic["overdue_cards"], 5) * 3
    score += min(topic["lapses"], 5) * 2
    score += min(topic["paper_questions"], 5) * 3
    if topic["coverage_status"] == "partially_covered":
        score += 6
    if topic["coverage_needs_review"]:
        score += 3
    if days_remaining is not None:
        score *= 1 + max(0, 14 - days_remaining) / 28
    return round(score, 1)


def revision_reasons(topic):
    reasons = []
    if topic["incorrect"]:
        reasons.append(f"{topic['incorrect']} practice question"
                       f"{'' if topic['incorrect'] == 1 else 's'} answered incorrectly")
    if topic["lapses"]:
        reasons.append(f"{topic['lapses']} flashcard recall"
                       f"{'' if topic['lapses'] == 1 else 's'} failed")
    if topic["overdue_cards"]:
        reasons.append(f"{topic['overdue_cards']} flashcard"
                       f"{'' if topic['overdue_cards'] == 1 else 's'} due for review")
    if topic["paper_questions"]:
        reasons.append(f"{topic['paper_questions']} question"
                       f"{'' if topic['paper_questions'] == 1 else 's'} in your uploaded papers")
    if topic["mastery_level"] == UNASSESSED and topic["taught"]:
        reasons.append("Taught in lectures but not practised yet")
    if topic["coverage_status"] == "partially_covered":
        reasons.append("Lectures covered only part of this topic")
    if topic["unanswered"]:
        reasons.append(f"{topic['unanswered']} practice question"
                       f"{'' if topic['unanswered'] == 1 else 's'} left unanswered")
    if topic["includes_superseded_work"]:
        reasons.append("Includes practice recorded against an earlier syllabus version")
    return reasons


def suggested_actions(topic):
    actions = []
    if topic["mastery_level"] != MASTERED:
        actions.append("practice_quiz")
    if topic["overdue_cards"] or not topic["cards"]:
        actions.append("flashcards")
    if topic["paper_questions"]:
        actions.append("past_papers")
    if topic["taught"] and (topic["mastery_level"] == STRUGGLING
                            or topic["coverage_status"] == "partially_covered"):
        actions.append("review_notes")
    return actions


def revision_plan(db, user, course_id: UUID, document_id, limit=20):
    """Order what to revise next from this student's own activity and the teaching record."""
    progress = student_progress(db, user, course_id, document_id)
    deadline = next_deadline(db, user.id, course_id)
    days = deadline["days_remaining"] if deadline else None
    recommendations = []
    waiting = []
    for unit in progress["units"]:
        for topic in unit["topics"]:
            practised = any(topic[key] for key in
                            ("answered", "reviews", "cards", "paper_questions", "unanswered"))
            entry = {"topic_id": topic["topic_id"], "title": topic["title"],
                     "unit_id": unit["id"], "unit_title": unit["title"],
                     "coverage_status": topic["coverage_status"], "taught": topic["taught"],
                     "mastery_level": topic["mastery_level"],
                     "mastery_score": topic["mastery_score"],
                     "paper_questions": topic["paper_questions"],
                     "overdue_cards": topic["overdue_cards"],
                     "incorrect_answers": topic["incorrect"], "lapses": topic["lapses"]}
            if not topic["taught"] and not practised:
                waiting.append({**entry, "priority": 0.0, "reasons": [
                    "Not taught in the available lectures yet"
                ], "suggested_actions": []})
                continue
            score = priority_score(topic, days)
            if score <= 0:
                continue
            recommendations.append({**entry, "priority": score, "reasons": revision_reasons(topic),
                                    "suggested_actions": suggested_actions(topic)})
    recommendations.sort(key=lambda item: (-item["priority"], item["title"], str(item["topic_id"])))
    waiting.sort(key=lambda item: (-item["paper_questions"], item["title"], str(item["topic_id"])))
    return {
        "course_id": course_id, "syllabus_document_id": document_id,
        "next_deadline": deadline, "teaching": progress["teaching"],
        "mastery": progress["mastery"], "recommendations": recommendations[:limit],
        "waiting_for_lecture": waiting[:limit],
    }


def revision_topic_priorities(db, user_id: UUID, course_id: UUID) -> list[UUID]:
    """Topic UUIDs of the current version that this student should revise first.

    Used by the study planner so a generated schedule starts with weak topics.
    """
    from app.services.syllabus_alignment_service import active_version

    document_id = active_version(db, course_id)
    signals = topic_signals(db, user_id, course_id, document_id)
    ranked = []
    for topic_id, item in signals.items():
        level, _ = mastery_level(item)
        if level == MASTERED:
            continue
        weight = (item["incorrect"] * 4 + item["lapses"] * 2 + item["overdue_cards"] * 3
                  + item["paper_questions"] * 3 + (40 if level == STRUGGLING else 20))
        ranked.append((-weight, str(topic_id), topic_id))
    ranked.sort()
    return [topic_id for _, _, topic_id in ranked]

