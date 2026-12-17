import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.core.constants import UserRole

embedding_module = ModuleType("sentence_transformers")
embedding_module.SentenceTransformer = object
embedding_module.CrossEncoder = object
sys.modules.setdefault("sentence_transformers", embedding_module)

from app.rag import service as rag_service
from app.rag.chunker import INDEX_VERSION, build_note_chunks, build_transcript_chunks
from app.services import course_service
from app.services.course_service import CourseService


def test_note_chunks_include_sections_and_question_answers():
    note = SimpleNamespace(
        id=uuid4(),
        title="Transactions",
        content={
            "sections": [
                {
                    "heading": "Atomicity",
                    "explanation": "All operations succeed or none do.",
                    "definitions": [
                        {"term": "Atomicity", "definition": "All or nothing."}
                    ],
                    "examples": [],
                    "formulas": [],
                    "instructor_emphasis": [],
                    "common_misconceptions": [],
                }
            ],
            "questions_and_answers": [
                {"question": "What is atomicity?", "answer": "All or nothing."}
            ],
        },
    )
    lecture = SimpleNamespace(id=uuid4(), course_id=uuid4(), title="Lecture 1")

    chunks = build_note_chunks(note, lecture)

    assert len(chunks) == 2
    assert chunks[0]["source_type"] == "note_section"
    assert "Atomicity: All or nothing." in chunks[0]["content"]
    assert chunks[1]["source_type"] == "note_qa"
    assert "What is atomicity?" in chunks[1]["content"]


def test_transcript_chunks_overlap_and_preserve_course_metadata():
    transcript = SimpleNamespace(content=" ".join(f"word{i}" for i in range(12)))
    lecture = SimpleNamespace(id=uuid4(), course_id=uuid4(), title="Lecture 1")

    chunks = build_transcript_chunks(
        transcript,
        lecture,
        chunk_size=6,
        overlap=2,
    )

    assert len(chunks) == 3
    assert chunks[0]["content"].split()[-2:] == chunks[1]["content"].split()[:2]
    assert chunks[1]["course_id"] == lecture.course_id


def test_answer_question_discards_invalid_source_ids(monkeypatch):
    chunk = SimpleNamespace(
        id=uuid4(),
        title="Atomicity",
        source_type="note_section",
        lecture_id=uuid4(),
        content="All operations in a transaction succeed or none do.",
    )
    monkeypatch.setattr(rag_service, "hybrid_search", lambda **_kwargs: [chunk])
    ensured = []
    monkeypatch.setattr(rag_service, "ensure_course_index",
                        lambda db, course_id: ensured.append(course_id))
    monkeypatch.setattr(
        rag_service,
        "rerank",
        lambda **_kwargs: [{"chunk": chunk, "score": 0.8}],
    )
    monkeypatch.setattr(
        rag_service.llm_client,
        "generate_content",
        lambda **_kwargs: {
            "answer": "Atomicity is all-or-nothing.",
            "confidence": 1.4,
            "sources": [1, 999, "1", True],
        },
    )

    course_id = uuid4()
    result = rag_service.answer_question(db=None, query="Define atomicity", course_id=course_id)

    assert result["answer"] == "Atomicity is all-or-nothing."
    # Searched only after making sure newly approved lectures are indexed.
    assert ensured == [course_id]
    assert result["confidence"] == 1.0
    assert [source["id"] for source in result["sources"]] == [1]


def test_student_can_access_only_enrolled_courses():
    student = SimpleNamespace(id=uuid4(), role=UserRole.STUDENT)
    course = SimpleNamespace(id=uuid4())
    service = CourseService(db=None)
    service.repo = SimpleNamespace(
        get_by_id=lambda _course_id: course,
        is_student_enrolled=lambda course_id, student_id: False,
    )

    with pytest.raises(HTTPException) as exc_info:
        service.get_course_for_user(course.id, student)

    assert exc_info.value.status_code == 403

    service.repo.is_student_enrolled = lambda course_id, student_id: True
    assert service.get_course_for_user(course.id, student) is course


def test_admin_role_does_not_bypass_course_access():
    admin = SimpleNamespace(id=uuid4(), role=UserRole.ADMIN)
    course = SimpleNamespace(id=uuid4(), teacher_id=uuid4())
    service = CourseService(db=None)
    service.repo = SimpleNamespace(
        get_by_id=lambda _course_id: course,
        is_student_enrolled=lambda _course_id, _student_id: False,
    )

    with pytest.raises(HTTPException) as exc_info:
        service.get_course_for_user(course.id, admin)

    assert exc_info.value.status_code == 403


def test_teacher_enrollment_by_email_is_idempotent():
    teacher = SimpleNamespace(id=uuid4(), role=UserRole.TEACHER)
    student = SimpleNamespace(
        id=uuid4(),
        role=UserRole.STUDENT,
        email="student@example.edu",
    )
    course = SimpleNamespace(
        id=uuid4(),
        teacher_id=teacher.id,
        students=[],
    )
    db = SimpleNamespace(commit=lambda: None)
    service = CourseService(db=db)
    service.repo = SimpleNamespace(get_by_id=lambda _course_id: course)
    service.user_repo = SimpleNamespace(get_by_email=lambda _email: student)

    first = service.enroll_student(course.id, student.email, teacher)
    second = service.enroll_student(course.id, student.email, teacher)

    assert first is student
    assert second is student
    assert course.students == [student]


def _institution_course_service(member: bool):
    teacher = SimpleNamespace(id=uuid4(), role=UserRole.TEACHER)
    student = SimpleNamespace(id=uuid4(), role=UserRole.STUDENT, email="other@example.edu")
    course = SimpleNamespace(id=uuid4(), teacher_id=teacher.id, students=[],
                             institution_id=uuid4())
    db = SimpleNamespace(commit=lambda: None,
                         scalar=lambda _query: uuid4() if member else None)
    service = CourseService(db=db)
    service.repo = SimpleNamespace(get_by_id=lambda _course_id: course)
    service.user_repo = SimpleNamespace(get_by_email=lambda _email: student)
    return service, course, student, teacher


def test_an_institution_course_cannot_enrol_a_student_from_elsewhere():
    service, course, student, teacher = _institution_course_service(member=False)
    with pytest.raises(HTTPException) as exc_info:
        service.enroll_student(course.id, student.email, teacher)
    # Same answer as an unknown email, so it does not reveal that the account exists.
    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == course_service.STUDENT_NOT_FOUND
    assert course.students == []


def test_an_institution_course_enrols_its_own_members():
    service, course, student, teacher = _institution_course_service(member=True)
    assert service.enroll_student(course.id, student.email, teacher) is student
    assert course.students == [student]


def _index_db(approved, indexed, version=INDEX_VERSION):
    """A database stub answering the two queries ensure_course_index makes."""
    db = Mock()
    db.execute.side_effect = [Mock(all=Mock(return_value=approved)),
                              Mock(all=Mock(return_value=indexed))]
    # The stored passages were built by the current chunker unless a test says otherwise.
    db.scalar.return_value = {"index_version": version}
    return db


def test_a_newly_approved_lecture_triggers_indexing(monkeypatch):
    from datetime import datetime, timedelta

    from app.rag import indexer

    calls = []
    monkeypatch.setattr(indexer, "index_course", lambda db, course_id: calls.append(course_id) or 3)
    course, old, new = uuid4(), uuid4(), uuid4()
    now = datetime(2026, 12, 6, 12, 0)

    # Every approved lecture indexed after its notes last changed: nothing to do.
    indexer.ensure_course_index(_index_db([(old, now)], [(old, now + timedelta(minutes=1))]), course)
    assert calls == []

    # A lecture approved since (the seeded demo lectures, any lecture before
    # anyone opened the tutor): the course is re-indexed.
    indexer.ensure_course_index(
        _index_db([(old, now), (new, now)], [(old, now + timedelta(minutes=1))]), course)
    assert calls == [course]

    # Notes edited after indexing are stale too.
    indexer.ensure_course_index(_index_db([(old, now + timedelta(hours=1))], [(old, now)]), course)
    assert calls == [course, course]

    # So are passages an older chunker built, which hid most of each transcript.
    indexer.ensure_course_index(
        _index_db([(old, now)], [(old, now + timedelta(minutes=1))], version=None), course)
    assert calls == [course, course, course]


def test_an_indexing_failure_does_not_break_answering(monkeypatch):
    from app.rag import indexer

    def explode(db, course_id):
        raise RuntimeError("embedding model unavailable")

    monkeypatch.setattr(indexer, "index_course", explode)
    db = _index_db([(uuid4(), None)], [])
    indexer.ensure_course_index(db, uuid4())  # logged, not raised
    db.rollback.assert_called_once()
