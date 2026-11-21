"""Opt-in workflow for an already migrated disposable PostgreSQL database.

Checks the parts that only a real database can show: that recomputing is idempotent,
that a question the course does not own never reaches mastery, that a syllabus version
change carries a student's work to the topic it became and to nothing else, and that one
student's answers never appear in another student's mastery.

Everything runs inside one rolled-back transaction with stubbed embeddings, so it calls
no provider and leaves no rows behind.
"""
import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

FIRST = {"units": [{"title": "Relational model", "number": "I", "topics": [
    {"title": "Normalisation"}, {"title": "Locking"},
]}]}
SECOND = {"units": [{"title": "Relational model", "number": "I", "topics": [
    {"title": "Normalization"}, {"title": "Locking"},
]}]}


def stub_embeddings(texts):
    vectors = []
    for text in texts:
        lowered = text.casefold()
        vectors.append([1.0, 0.0] + [0.0] * 382 if "normali" in lowered
                       else [0.0, 1.0] + [0.0] * 382 if "locking" in lowered
                       else [0.5, 0.5] + [0.0] * 382)
    return vectors


def question(topic_id, prompt):
    return {"topic_id": str(topic_id), "prompt": prompt,
            "options": ["a", "b", "c", "d"], "correct_index": 0,
            "explanation": "because", "lecture_ids": []}


def answer(correct):
    return {"choice": 0 if correct else 1, "seconds": 10, "correct": correct,
            "correct_index": 0, "explanation": "because", "lecture_ids": []}


@pytest.mark.skipif(os.getenv("AUDAXITY_DATABASE_INTEGRATION") != "1",
                    reason="Requires an already migrated disposable PostgreSQL database")
def test_mastery_is_rebuildable_version_safe_and_private(monkeypatch, tmp_path):
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from app.ai.syllabus import structurer
    from app.core.constants import UserRole
    from app.database.database import engine
    from app.models.course import Course
    from app.models.practice_exam import PracticeExam
    from app.models.question_topic_mapping import QuestionTopicMapping
    from app.models.syllabus import SyllabusTopic
    from app.models.topic_mastery import (
        INSUFFICIENT_EVIDENCE, LEARNING, NOT_ASSESSED, TopicMastery,
    )
    from app.models.user import User
    from app.services import syllabus_document_service as service_module
    from app.services.mastery_report_service import cohort_insights, mastery_overview
    from app.services.question_mapping_service import sync_exam_mappings
    from app.services.topic_mastery_service import recompute_course_mastery

    monkeypatch.setattr(service_module, "embed_documents", stub_embeddings)
    hierarchy = {"value": FIRST}
    monkeypatch.setattr(structurer.llm_client, "generate_content",
                        lambda **_: hierarchy["value"], raising=False)
    unique = uuid4().hex
    path = tmp_path / "syllabus.txt"
    path.write_text("Unit I\nNormalisation\nLocking", encoding="utf-8")

    def titles(db, document_id):
        return {topic.title: topic.id for topic in db.scalars(select(SyllabusTopic).where(
            SyllabusTopic.syllabus_document_id == document_id))}

    with engine.connect() as conn, conn.begin() as outer:
        with Session(bind=conn, join_transaction_mode="create_savepoint",
                     expire_on_commit=False) as db:
            teacher = User(email=f"mastery-teacher-{unique}@example.invalid",
                           full_name="Teacher", password_hash="unused",
                           role=UserRole.TEACHER)
            student = User(email=f"mastery-student-{unique}@example.invalid",
                           full_name="Student", password_hash="unused",
                           role=UserRole.STUDENT)
            other = User(email=f"mastery-other-{unique}@example.invalid",
                         full_name="Other", password_hash="unused",
                         role=UserRole.STUDENT)
            db.add_all([teacher, student, other])
            db.flush()
            course = Course(name="Mastery", code=f"MK{unique[:8]}", teacher_id=teacher.id)
            course.students.extend([student, other])
            db.add(course)
            db.flush()

            documents = service_module.SyllabusDocumentService(db)
            first = documents.upload_document(course.id, path, path.name)
            documents.parse(first)
            documents.confirm(first)
            v1 = titles(db, first.id)

            # A topic belonging to no syllabus document: the legacy case the live
            # database is full of.
            legacy = SyllabusTopic(course_id=course.id, title="Binary search",
                                   position=0)
            db.add(legacy)
            db.flush()

            now = datetime.now(UTC)
            exam = PracticeExam(
                user_id=student.id, course_id=course.id, difficulty="medium",
                duration_minutes=None, created_at=now - timedelta(days=1),
                questions=[question(v1["Normalisation"], "What is 3NF?"),
                           question(v1["Normalisation"], "What is BCNF?"),
                           question(v1["Normalisation"], "What is 2NF?"),
                           question(legacy.id, "What is the cost of binary search?")],
                result={"score": 1, "total": 4,
                        "submitted_at": (now - timedelta(days=1)).isoformat(),
                        "late": False,
                        "feedback": [answer(True), answer(False), answer(False),
                                     answer(True)]},
            )
            db.add(exam)
            db.flush()

            assert sync_exam_mappings(db, exam) == 4
            db.flush()

            # --- the engine rebuilds rather than accumulates ---------------------
            first_run = recompute_course_mastery(db, student.id, course.id, first.id,
                                                 commit=False)
            db.flush()
            rows = {row.topic_id: row for row in db.scalars(select(TopicMastery).where(
                TopicMastery.user_id == student.id,
                TopicMastery.syllabus_document_id == first.id))}
            normalisation = rows[v1["Normalisation"]]
            assert normalisation.attempts == 3
            assert normalisation.correct == 1
            assert normalisation.distinct_questions == 3
            assert normalisation.category == LEARNING
            assert normalisation.evidence["explanation"]

            # The legacy question was answered and is still in the exam, but it belongs
            # to no version, so it attributes to nothing here.
            assert first_run["unattributed_attempts"] == 1
            assert legacy.id not in rows
            assert v1["Locking"] not in rows

            before = {key: getattr(normalisation, key) for key in (
                "attempts", "correct", "incorrect", "distinct_questions",
                "estimated_mastery", "demonstrated_mastery", "confidence", "category",
                "interval_days", "repetitions")}
            for _ in range(3):
                recompute_course_mastery(db, student.id, course.id, first.id,
                                         commit=False)
                db.flush()
            db.expire_all()
            repeated = db.scalar(select(TopicMastery).where(
                TopicMastery.user_id == student.id,
                TopicMastery.topic_id == v1["Normalisation"],
                TopicMastery.syllabus_document_id == first.id))
            assert {key: getattr(repeated, key) for key in before} == before
            assert db.scalar(select(TopicMastery.id).where(
                TopicMastery.user_id == student.id,
                TopicMastery.topic_id == v1["Normalisation"],
                TopicMastery.syllabus_document_id == first.id,
            ).order_by(TopicMastery.id)) is not None
            assert len(list(db.scalars(select(TopicMastery).where(
                TopicMastery.user_id == student.id,
                TopicMastery.topic_id == v1["Normalisation"])))) == 1

            # The student's answers are exactly as they were saved.
            db.refresh(exam)
            assert exam.result["feedback"][1]["choice"] == 1
            assert len(exam.questions) == 4

            # --- another student sees none of it ---------------------------------
            recompute_course_mastery(db, other.id, course.id, first.id, commit=False)
            db.flush()
            assert not list(db.scalars(select(TopicMastery).where(
                TopicMastery.user_id == other.id)))
            overview = mastery_overview(db, other, course.id, first.id)
            assert overview["mastery"]["attempts"] == 0
            assert all(topic["category"] == NOT_ASSESSED
                       for unit in overview["units"] for topic in unit["topics"])

            # --- a new version carries the work to its successor only -------------
            hierarchy["value"] = SECOND
            second_path = tmp_path / "syllabus2.txt"
            second_path.write_text("Unit I\nNormalization\nLocking", encoding="utf-8")
            second = documents.upload_document(course.id, second_path, second_path.name)
            documents.parse(second)
            documents.confirm(second)
            v2 = titles(db, second.id)
            assert v2["Normalization"] != v1["Normalisation"]

            recompute_course_mastery(db, student.id, course.id, second.id, commit=False)
            db.flush()
            carried = {row.topic_id: row for row in db.scalars(select(TopicMastery).where(
                TopicMastery.user_id == student.id,
                TopicMastery.syllabus_document_id == second.id))}
            moved = carried[v2["Normalization"]]
            assert moved.attempts == 3
            assert moved.evidence["includes_superseded_work"] is True
            # Nothing landed on the topic that was never practised.
            assert v2["Locking"] not in carried
            # Version one keeps its own row; history is not rewritten.
            assert db.scalar(select(TopicMastery.attempts).where(
                TopicMastery.user_id == student.id,
                TopicMastery.syllabus_document_id == first.id,
                TopicMastery.topic_id == v1["Normalisation"])) == 3

            # --- the teacher's view is counts with a sample size ------------------
            db.refresh(course)
            insights = cohort_insights(db, course, second.id)
            assert insights["students_enrolled"] == 2
            by_topic = {item["topic_id"]: item for item in insights["topics"]}
            practised = by_topic[v2["Normalization"]]
            assert practised["students_assessed"] == 1
            # One assessed student is below the reporting floor, so no average is shown.
            assert practised["reportable"] is False
            assert practised["average_estimated_mastery"] is None
            assert "1 student assessed" in practised["note"]
            relaxed = cohort_insights(db, course, second.id, minimum=1)
            assert relaxed["topics"] and any(
                item["average_estimated_mastery"] is not None
                for item in relaxed["topics"])
            assert all("user_id" not in item and "student_id" not in item
                       for item in relaxed["topics"])

            mappings = list(db.scalars(select(QuestionTopicMapping).where(
                QuestionTopicMapping.course_id == course.id)))
            assert len(mappings) == 4
            assert {row.provenance for row in mappings} == {"quiz_metadata"}
            # Syncing again adds nothing.
            assert sync_exam_mappings(db, exam) == 4
            db.flush()
            assert len(list(db.scalars(select(QuestionTopicMapping).where(
                QuestionTopicMapping.course_id == course.id)))) == 4

            db.flush()
        outer.rollback()
