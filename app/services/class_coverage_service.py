"""Comparing what a class planned to teach with what its lecture actually taught.

This reuses the existing syllabus alignment entirely. Nothing here runs a model or
re-reads a transcript: alignment already maps a lecture's transcript to syllabus
topics with verbatim evidence, and this service only joins that result against the
topics the plan allocated to the class.

Three readings come out of it, and they are kept separate because they mean different
things to a teacher:

- Taught as planned: a topic the class intended to cover, which the lecture evidences.
- Missed: a topic the class intended to cover, with no evidence in the lecture. The
  honest reading of "I ran out of time", and the one worth acting on.
- Taught additionally: a topic the lecture evidences that this class did not plan. Not
  a mistake. It is usually a teacher answering a question or covering ground early,
  and the plan should learn from it rather than flag it as an error.

A planned topic's subtopics count towards it. Only top-level topics are scheduled, so
a lecture that evidences "ER diagrams" has taught part of its parent "Relational
model", and reporting the parent as untaught would be wrong.

Only evidence against the plan's own syllabus version is compared. After a newer
syllabus is confirmed a lecture may be aligned to it, and the same topic then exists
twice; comparing across versions would call a taught topic missed and list its other
copy as taught beyond the plan.
"""
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.ai.syllabus.alignment import STATUS_RANK, coverage_stats
from app.models.lecture import Lecture
from app.models.syllabus import SyllabusTopic
from app.models.syllabus_mapping import SyllabusMapping
from app.models.teaching_plan import CLASS_COMPLETED, PlannedClass, PlannedClassTopic
from app.services.syllabus_alignment_service import active_version
from app.services.syllabus_coverage_service import normalized_mapping

# A topic is credited as taught at this rank or above. "mentioned" deliberately does
# not count: a topic named in passing was not taught, and counting it would let a plan
# report itself complete on the strength of a single sentence.
TAUGHT_AT = STATUS_RANK["partially_covered"]


def _descendants(db: Session, topic_ids: list) -> dict:
    """Map each allocated topic to itself plus every topic beneath it."""
    family = {topic_id: {topic_id} for topic_id in topic_ids}
    frontier = {topic_id: topic_id for topic_id in topic_ids}
    # Syllabus nesting is bounded at eight levels by the structurer, so this walk
    # terminates; the depth guard is here in case that bound ever changes.
    for _ in range(8):
        if not frontier:
            break
        rows = db.execute(
            select(SyllabusTopic.id, SyllabusTopic.parent_id).where(
                SyllabusTopic.parent_id.in_(list(frontier))
            )
        ).all()
        if not rows:
            break
        frontier = {
            child: frontier[parent] for child, parent in rows if parent in frontier
        }
        for child, root in frontier.items():
            family[root].add(child)
    return family


def class_delivery(db: Session, planned_class: PlannedClass) -> dict:
    """What this class planned, what its lectures taught, and the difference."""
    links = list(db.scalars(
        select(PlannedClassTopic)
        .where(PlannedClassTopic.planned_class_id == planned_class.id)
        .options(joinedload(PlannedClassTopic.syllabus_topic))
        .order_by(PlannedClassTopic.position)
    ).unique())
    planned_topics = [link.syllabus_topic for link in links if link.syllabus_topic]
    planned_ids = [topic.id for topic in planned_topics]

    lectures = list(db.scalars(
        select(Lecture)
        .where(Lecture.planned_class_id == planned_class.id)
        .order_by(Lecture.created_at)
    ))

    report = {
        "planned_class_id": planned_class.id,
        "sequence": planned_class.sequence,
        "title": planned_class.title,
        "status": planned_class.status,
        "marked_held": planned_class.status == CLASS_COMPLETED,
        "lectures": [
            {"lecture_id": item.id, "title": item.title,
             "alignment_status": item.alignment_status,
             "alignment_error": item.alignment_error,
             "created_at": item.created_at}
            for item in lectures
        ],
        "planned_topics": [],
        "taught_additionally": [],
        "missed": [],
        # False when the lectures were aligned only to another syllabus version,
        # so nothing can be said about this plan's topics.
        "comparable": True,
    }

    if not lectures:
        report["planned_topics"] = [{
            "syllabus_topic_id": topic.id, "title": topic.title,
            "status": "not_covered", "evidence": [], "needs_review": False,
            "confidence": 0.0, "explanation": None,
        } for topic in planned_topics]
        report["missed"] = [topic.title for topic in planned_topics]
        report.update(coverage_stats(["not_covered"] * len(planned_topics)))
        report["message"] = (
            "No lecture has been linked to this class yet, so nothing can be compared."
            if planned_class.status != CLASS_COMPLETED else
            "This class is marked as held, but no lecture recording is linked to it, "
            "so there is no evidence of what was taught."
        )
        return report

    version = planned_class.plan.syllabus_document_id
    lecture_ids = [item.id for item in lectures]
    rows = db.execute(
        select(SyllabusMapping, SyllabusTopic)
        .join(SyllabusTopic, SyllabusTopic.id == SyllabusMapping.syllabus_topic_id)
        .where(SyllabusMapping.lecture_id.in_(lecture_ids),
               SyllabusTopic.syllabus_document_id == version)
        .order_by(SyllabusTopic.position, SyllabusTopic.id)
    ).all()
    if not rows and planned_topics:
        elsewhere = db.scalar(
            select(SyllabusMapping.id)
            .join(SyllabusTopic, SyllabusTopic.id == SyllabusMapping.syllabus_topic_id)
            .where(SyllabusMapping.lecture_id.in_(lecture_ids),
                   SyllabusTopic.syllabus_document_id != version)
            .limit(1)
        )
        if elsewhere is not None:
            return _not_comparable(db, report, planned_class, planned_topics, version)

    # Strongest evidence per topic across every lecture linked to this class.
    best: dict = {}
    for row, topic in rows:
        mapping = normalized_mapping(row, topic)
        current = best.get(topic.id)
        if current is None or STATUS_RANK[mapping["status"]] > STATUS_RANK[current["status"]]:
            best[topic.id] = {**mapping, "title": topic.title}

    family = _descendants(db, planned_ids) if planned_ids else {}
    planned_report = []
    for topic in planned_topics:
        related = family.get(topic.id, {topic.id})
        candidates = [best[item] for item in related if item in best]
        if candidates:
            strongest = max(candidates, key=lambda item: STATUS_RANK[item["status"]])
            planned_report.append({
                "syllabus_topic_id": topic.id,
                "title": topic.title,
                "status": strongest["status"],
                "confidence": strongest["confidence"],
                "evidence": strongest["evidence"],
                "explanation": strongest["explanation"],
                "needs_review": strongest["needs_review"],
                # Which topic actually produced the evidence: the topic itself, or one
                # of its subtopics. A teacher chasing a gap needs to know which.
                "evidenced_by": strongest["title"],
            })
        else:
            planned_report.append({
                "syllabus_topic_id": topic.id, "title": topic.title,
                "status": "not_covered", "confidence": 0.0, "evidence": [],
                "explanation": None, "needs_review": False, "evidenced_by": None,
            })

    covered_family = {item for topic_id in planned_ids
                      for item in family.get(topic_id, {topic_id})}
    additional = [
        item for topic_id, item in best.items()
        if topic_id not in covered_family and STATUS_RANK[item["status"]] >= TAUGHT_AT
    ]

    report["planned_topics"] = planned_report
    report["missed"] = [
        item["title"] for item in planned_report
        if STATUS_RANK[item["status"]] < TAUGHT_AT
    ]
    report["taught_additionally"] = [{
        "syllabus_topic_id": item["syllabus_topic_id"],
        "title": item["title"],
        "status": item["status"],
        "evidence": item["evidence"],
    } for item in additional]
    report.update(coverage_stats([item["status"] for item in planned_report]))
    report["message"] = _message(planned_report, report["missed"], additional,
                                 lectures)
    return report


def _not_comparable(db, report, planned_class, planned_topics, version) -> dict:
    """The lectures were aligned to another syllabus version than the plan's."""
    report["comparable"] = False
    report["planned_topics"] = [{
        "syllabus_topic_id": topic.id, "title": topic.title,
        "status": "not_covered", "confidence": 0.0, "evidence": [],
        "explanation": None, "needs_review": False, "evidenced_by": None,
    } for topic in planned_topics]
    report.update(coverage_stats(["not_covered"] * len(planned_topics)))
    plan_is_older = version != active_version(db, planned_class.plan.course_id)
    report["message"] = (
        "The linked lecture was checked against a different version of the syllabus "
        "from the one this plan follows, so the two cannot be compared topic by topic. "
        + ("Propose and approve a plan from the current syllabus to compare classes "
           "again." if plan_is_older else
           "Retry the lecture's syllabus alignment to compare it with this plan.")
    )
    return report


def _message(planned_report, missed, additional, lectures) -> str:
    pending = [item for item in lectures if item.alignment_status in
               (None, "pending", "failed")]
    if pending and not any(item["evidence"] for item in planned_report):
        return ("Syllabus alignment has not completed for the linked lecture, so this "
                "comparison is not ready. Retry alignment from the lecture.")
    if not planned_report:
        return ("This class has no syllabus topics allocated, so there is nothing to "
                "compare the lecture against.")
    parts = []
    if missed:
        parts.append(
            f"{len(missed)} planned topic{'' if len(missed) == 1 else 's'} "
            f"{'has' if len(missed) == 1 else 'have'} no evidence in the recording"
        )
    else:
        parts.append("Every planned topic has evidence in the recording")
    if additional:
        parts.append(
            f"{len(additional)} topic{'' if len(additional) == 1 else 's'} outside the "
            f"plan {'was' if len(additional) == 1 else 'were'} also taught"
        )
    return ". ".join(parts) + "."
