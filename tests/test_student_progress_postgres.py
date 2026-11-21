"""Opt-in workflow for an already migrated disposable PostgreSQL database.

Verifies that confirming a new syllabus version carries a student's earlier work into
it without rewriting or deleting anything. Everything runs inside one rolled-back
transaction, with stubbed embeddings and no provider calls.
"""
import os
from datetime import UTC, datetime
from uuid import uuid4

import pytest

FIRST = {"units": [{"title": "Relational model", "number": "I", "topics": [
    {"title": "Normalisation"}, {"title": "Locking"},
]}]}
# Version two renames one topic and keeps the other.
SECOND = {"units": [{"title": "Relational model", "number": "I", "topics": [
    {"title": "Normalization"}, {"title": "Locking"},
]}]}


def stub_embeddings(texts):
    """Matching titles get matching vectors, so linking is deterministic."""
    vectors = []
    for text in texts:
        lowered = text.casefold()
        vectors.append([1.0, 0.0] + [0.0] * 382 if "normali" in lowered
                       else [0.0, 1.0] + [0.0] * 382 if "locking" in lowered
                       else [0.5, 0.5] + [0.0] * 382)
    return vectors


@pytest.mark.skipif(os.getenv("AUDAXITY_DATABASE_INTEGRATION") != "1",
                    reason="Requires an already migrated disposable PostgreSQL database")
def test_student_work_follows_a_renamed_topic_into_a_new_version(monkeypatch, tmp_path):
    from sqlalchemy import func, select
    from sqlalchemy.orm import Session

    from app.ai.syllabus import structurer
    from app.core.constants import UserRole
    from app.database.database import engine
    from app.models.course import Course
    from app.models.flashcard import Flashcard, FlashcardReview
    from app.models.practice_exam import PracticeExam
    from app.models.syllabus import SyllabusTopic
    from app.models.syllabus_topic_link import SyllabusTopicLink
    from app.models.user import User
    from app.services import syllabus_document_service as service_module
    from app.services.flashcard_service import FlashcardService
    from app.services.student_progress_service import student_progress
    from app.services.syllabus_continuity_service import student_continuity_report

    monkeypatch.setattr(service_module, "embed_documents", stub_embeddings)
    hierarchy = {"value": FIRST}
    monkeypatch.setattr(structurer.llm_client, "generate_content",
                        lambda **_: hierarchy["value"], raising=False)
    unique = uuid4().hex
    path = tmp_path / "syllabus.txt"
    path.write_text("Unit I\nNormalisation\nLocking", encoding="utf-8")

    def titles(db, document_id):
        return {topic.title: topic.id for topic in db.scalars(select(SyllabusTopic).where(
            SyllabusTopic.syllabus_document_id == document_id
        ))}

    with engine.connect() as conn, conn.begin() as outer:
        with Session(bind=conn, join_transaction_mode="create_savepoint",
                     expire_on_commit=False) as db:
            teacher = User(email=f"continuity-teacher-{unique}@example.invalid",
                           full_name="Teacher", password_hash="unused", role=UserRole.TEACHER)
            student = User(email=f"continuity-student-{unique}@example.invalid",
                           full_name="Student", password_hash="unused", role=UserRole.STUDENT)
            db.add_all([teacher, student])
            db.flush()
            course = Course(name="Continuity", code=f"CK{unique[:8]}", teacher_id=teacher.id)
            course.students.append(student)
            db.add(course)
            db.flush()

            documents = service_module.SyllabusDocumentService(db)
            first = documents.upload_document(course.id, path, path.name)
            documents.parse(first)
            documents.confirm(first)
            v1 = titles(db, first.id)

            now = datetime.now(UTC)
            card = Flashcard(user_id=student.id, course_id=course.id,
                             topic_id=v1["Normalisation"], kind="definition", origin="syllabus",
                             front="What is 3NF?", back="No transitive dependencies", due_at=now)
            db.add(card)
            db.flush()
            db.add(FlashcardReview(card_id=card.id, sequence=1, rating=4, reviewed_at=now,
                                   due_at=now, interval_days=1))
            db.add(PracticeExam(
                user_id=student.id, course_id=course.id, difficulty="medium",
                duration_minutes=None,
                questions=[{"topic_id": str(v1["Normalisation"]), "prompt": "Which form?",
                            "options": ["1NF", "2NF", "3NF", "BCNF"], "correct_index": 2,
                            "explanation": "Removed in 3NF.", "lecture_ids": []}],
                result={"score": 0, "total": 1, "submitted_at": now.isoformat(), "late": False,
                        "feedback": [{"choice": 0, "correct": False, "correct_index": 2,
                                      "explanation": "", "lecture_ids": []}]},
            ))
            db.commit()

            hierarchy["value"] = SECOND
            second = documents.upload_document(course.id, path, path.name)
            documents.parse(second)
            documents.confirm(second)
            v2 = titles(db, second.id)

            assert second.is_active and not first.is_active and second.version == 2
            # The superseded version keeps its own topic rows.
            assert db.scalar(select(func.count()).select_from(SyllabusTopic).where(
                SyllabusTopic.syllabus_document_id == first.id)) == 2
            links = {(row.previous_topic_id, row.current_topic_id): row for row in db.scalars(
                select(SyllabusTopicLink).where(SyllabusTopicLink.course_id == course.id))}
            assert links[(v1["Locking"], v2["Locking"])].method == "title"
            assert links[(v1["Normalisation"], v2["Normalization"])].method == "embedding"

            documents.link_previous_version(second, first.id)
            db.commit()
            assert db.scalar(select(func.count()).select_from(SyllabusTopicLink).where(
                SyllabusTopicLink.course_id == course.id)) == len(links)

            deck = FlashcardService(db, student).deck(course.id, False, 0, 100,
                                                      topic_id=v2["Normalization"])
            assert len(deck["cards"]) == 1
            assert deck["cards"][0].topic_id == v1["Normalisation"]
            assert deck["cards"][0].syllabus_status == "superseded"
            assert deck["cards"][0].current_topic_id == v2["Normalization"]

            progress = student_progress(db, student, course.id, second.id)
            rows = {topic["title"]: topic for unit in progress["units"]
                    for topic in unit["topics"]}
            assert set(rows) == {"Normalization", "Locking"}
            assert progress["teaching"]["not_covered"] == 2
            assert progress["teaching"]["covered"] == 0
            carried = rows["Normalization"]
            assert carried["mastery_level"] == "developing"
            assert (carried["answered"], carried["incorrect"], carried["reviews"],
                    carried["cards"]) == (1, 1, 1, 1)
            assert carried["includes_superseded_work"] is True
            # No lecture taught anything, so nothing is mastered by coverage alone.
            assert rows["Locking"]["mastery_level"] == "unassessed"

            report = student_continuity_report(db, student.id, course.id, second.id)
            assert report["superseded"] == 1
            assert [(item["title"], item["current_title"], item["flashcards"],
                     item["practice_questions"]) for item in report["items"]] == [
                ("Normalisation", "Normalization", 1, 1)]
        outer.rollback()
