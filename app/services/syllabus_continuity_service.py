"""Carry student work across syllabus versions without rewriting or deleting it.

Confirming a syllabus version materialises new topic rows with new UUIDs. Flashcards,
practice questions, extracted exam questions and study plans keep pointing at the UUIDs
they were created against, which is what preserves their history. These helpers record
and resolve the relationship between an old topic and its counterpart in a newer version
so student work can still be reported, filtered and prioritised against the active
syllabus. Resolution happens at read time; no student row is modified here.
"""
import logging
import math
import unicodedata
from collections import Counter, defaultdict
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.ai.syllabus.alignment import topic_scope
from app.models.flashcard import Flashcard
from app.models.practice_exam import PracticeExam
from app.models.question_paper import QuestionPaper
from app.models.study_plan import StudyGoal
from app.models.syllabus import SyllabusTopic
from app.models.syllabus_topic_link import SyllabusTopicLink

logger = logging.getLogger(__name__)

# A successor must be a close semantic match. Below this the topic counts as retired,
# which reports honestly instead of attaching a student's history to the wrong topic.
MIN_TOPIC_CONTINUITY = 0.78
MAX_LINK_HOPS = 10

CURRENT = "current"
SUPERSEDED = "superseded"
RETIRED = "retired"
MANUAL = "manual"


def normalized_title(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def link_versions(db, course_id: UUID, previous_document_id, document_id) -> int:
    """Record the successor of every topic in the previously confirmed version.

    An identical title that is unambiguous on both sides wins. Otherwise the nearest
    topic embedding decides, and only above `MIN_TOPIC_CONTINUITY`. Repeated calls add
    nothing new, so re-confirming a version stays idempotent.
    """
    if previous_document_id is None or document_id is None or previous_document_id == document_id:
        return 0
    previous = list(db.scalars(topic_scope(course_id, previous_document_id)
                               .order_by(SyllabusTopic.position, SyllabusTopic.id)))
    current = list(db.scalars(topic_scope(course_id, document_id)
                              .order_by(SyllabusTopic.position, SyllabusTopic.id)))
    if not previous or not current:
        return 0
    current_titles = Counter(normalized_title(topic.title) for topic in current)
    previous_titles = Counter(normalized_title(topic.title) for topic in previous)
    by_title = {normalized_title(topic.title): topic for topic in current
                if current_titles[normalized_title(topic.title)] == 1}
    embedded = topic_scope(course_id, document_id).where(SyllabusTopic.embedding.is_not(None))
    rows = []
    for topic in previous:
        key = normalized_title(topic.title)
        match = by_title.get(key) if previous_titles[key] == 1 else None
        method, similarity = "title", 1.0
        if match is None:
            if topic.embedding is None:
                continue
            distance = SyllabusTopic.embedding.cosine_distance(topic.embedding)
            found = db.execute(embedded.add_columns(distance)
                               .order_by(distance, SyllabusTopic.id).limit(1)).first()
            if found is None:
                continue
            candidate, difference = found
            score = 1 - difference
            if not (math.isfinite(score) and score >= MIN_TOPIC_CONTINUITY):
                continue
            match, method, similarity = candidate, "embedding", round(min(1.0, score), 3)
        if match.id == topic.id:
            continue
        rows.append({"course_id": course_id, "previous_topic_id": topic.id,
                     "current_topic_id": match.id, "method": method, "similarity": similarity})
    for offset in range(0, len(rows), 200):
        batch = rows[offset:offset + 200]
        statement = insert(SyllabusTopicLink).values(batch)
        db.execute(statement.on_conflict_do_nothing(constraint="uq_syllabus_topic_links_pair"))
    return len(rows)


def topic_documents(db, course_id: UUID) -> dict[UUID, UUID | None]:
    return dict(db.execute(select(SyllabusTopic.id, SyllabusTopic.syllabus_document_id)
                           .where(SyllabusTopic.course_id == course_id)).all())


def forward_links(db, course_id: UUID) -> dict[UUID, list[UUID]]:
    links = defaultdict(list)
    for previous, current in db.execute(select(
        SyllabusTopicLink.previous_topic_id, SyllabusTopicLink.current_topic_id,
    ).where(SyllabusTopicLink.course_id == course_id).order_by(SyllabusTopicLink.created_at)):
        links[previous].append(current)
    return links


def backward_links(db, course_id: UUID) -> dict[UUID, list[UUID]]:
    links = defaultdict(list)
    for previous, current in db.execute(select(
        SyllabusTopicLink.previous_topic_id, SyllabusTopicLink.current_topic_id,
    ).where(SyllabusTopicLink.course_id == course_id)):
        links[current].append(previous)
    return links


class TopicContinuity:
    """Resolves topic UUIDs against one chosen syllabus version."""

    def __init__(self, db, course_id: UUID, document_id):
        self.course_id = course_id
        self.document_id = document_id
        self.documents = topic_documents(db, course_id)
        self.forward = forward_links(db, course_id)
        self.backward = backward_links(db, course_id)

    def resolve(self, topic_id) -> tuple[str, UUID | None]:
        """Return this topic's standing in the chosen version and its counterpart there."""
        if topic_id is None:
            return MANUAL, None
        document = self.documents.get(topic_id)
        if topic_id not in self.documents:
            # The topic row is gone, so only the student's own record remains.
            return RETIRED, None
        if document is None:
            # Manual topics belong to the legacy scope, which is itself a valid report.
            return (CURRENT, topic_id) if self.document_id is None else (MANUAL, None)
        if self.document_id is None:
            return RETIRED, None
        if document == self.document_id:
            return CURRENT, topic_id
        seen = {topic_id}
        frontier = [topic_id]
        for _ in range(MAX_LINK_HOPS):
            following = []
            for item in frontier:
                for successor in self.forward.get(item, ()):
                    if successor in seen:
                        continue
                    if self.documents.get(successor) == self.document_id:
                        return SUPERSEDED, successor
                    seen.add(successor)
                    following.append(successor)
            if not following:
                break
            frontier = following
        return RETIRED, None

    def ancestors(self, topic_id: UUID) -> list[UUID]:
        """Every earlier topic UUID that resolves to this one, nearest first."""
        found = []
        seen = {topic_id}
        frontier = [topic_id]
        for _ in range(MAX_LINK_HOPS):
            preceding = []
            for item in frontier:
                for previous in self.backward.get(item, ()):
                    if previous in seen:
                        continue
                    seen.add(previous)
                    found.append(previous)
                    preceding.append(previous)
            if not preceding:
                break
            frontier = preceding
        return found

    def equivalents(self, topic_id: UUID) -> list[UUID]:
        """The topic itself plus its earlier UUIDs, for querying a student's history."""
        return [topic_id, *self.ancestors(topic_id)]


USAGE_KINDS = ("flashcards", "practice_questions", "paper_questions", "plan_targets")


def parse_topic_id(value):
    try:
        return UUID(value) if isinstance(value, str) else value if isinstance(value, UUID) else None
    except ValueError:
        return None


def student_topic_usage(db, user_id: UUID, course_id: UUID) -> dict[UUID, dict[str, int]]:
    """Count the student's saved work against each topic UUID it was created against."""
    usage = defaultdict(lambda: dict.fromkeys(USAGE_KINDS, 0))
    for topic_id in db.scalars(select(Flashcard.topic_id).where(
        Flashcard.user_id == user_id, Flashcard.course_id == course_id,
        Flashcard.topic_id.is_not(None),
    )):
        usage[topic_id]["flashcards"] += 1
    for questions in db.scalars(select(PracticeExam.questions).where(
        PracticeExam.user_id == user_id, PracticeExam.course_id == course_id,
    )):
        for question in questions or ():
            if topic_id := parse_topic_id(question.get("topic_id")):
                usage[topic_id]["practice_questions"] += 1
    for questions in db.scalars(select(QuestionPaper.questions).where(
        QuestionPaper.user_id == user_id, QuestionPaper.course_id == course_id,
    )):
        for question in questions or ():
            if topic_id := parse_topic_id(question.get("topic_id")):
                usage[topic_id]["paper_questions"] += 1
    for targets in db.scalars(select(StudyGoal.targets).where(
        StudyGoal.user_id == user_id, StudyGoal.course_id == course_id,
    )):
        for target in targets or ():
            if topic_id := parse_topic_id(target.get("id")):
                usage[topic_id]["plan_targets"] += 1
    return usage


def student_continuity_report(db, user_id: UUID, course_id: UUID, document_id):
    """Report how this student's saved work relates to the chosen syllabus version.

    Nothing is changed. Items the active syllabus no longer contains are listed so the
    student can see what their earlier practice belongs to and act on it deliberately.
    """
    continuity = TopicContinuity(db, course_id, document_id)
    titles = dict(db.execute(select(SyllabusTopic.id, SyllabusTopic.title)
                             .where(SyllabusTopic.course_id == course_id)).all())
    usage = student_topic_usage(db, user_id, course_id)
    counts = dict.fromkeys((CURRENT, SUPERSEDED, RETIRED, MANUAL), 0)
    items = []
    for topic_id, used in usage.items():
        status, current = continuity.resolve(topic_id)
        counts[status] += 1
        if status == CURRENT:
            continue
        items.append({
            "topic_id": topic_id, "title": titles.get(topic_id, "Removed topic"),
            "status": status, "current_topic_id": current,
            "current_title": titles.get(current) if current else None, **used,
        })
    items.sort(key=lambda item: (-sum(item[kind] for kind in USAGE_KINDS),
                                 item["title"], str(item["topic_id"])))
    return {
        "course_id": course_id, "syllabus_document_id": document_id,
        "topics_with_work": len(usage), **counts, "items": items,
    }
