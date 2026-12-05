"""API-level permission/processing contracts without a live database or AI calls."""
import os
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

if os.getenv("AUDAXITY_DATABASE_INTEGRATION") != "1":
    os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://test:test@localhost/audaxity_test_unused")
os.environ["JWT_SECRET_KEY"] = "audaxity-test-only-not-a-real-secret"

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from app.api.v1.notes import router as notes
from app.api.v1.lectures import router as lectures
from app.api.v1.auth import router as auth
from app.api.v1.syllabus import coverage
from app.api.v1 import student_progress as progress
from app.api.v1 import mastery as mastery_api
from app.api.v1.syllabus.router import course_router as syllabus_courses, router as syllabus_router
from app.core.constants import NoteStatus, UserRole
from app.database.dependencies.auth import get_current_user
from app.database.dependencies.database import get_db
from app.services.course_service import CourseService
from app.schemas.course import CourseCreate


@pytest.fixture
def environment(monkeypatch, tmp_path):
    app = FastAPI()
    for router in [notes.router, lectures.router, auth.router, syllabus_router, syllabus_courses, coverage.router, progress.router, mastery_api.router]:
        app.include_router(router, prefix="/api/v1")
    db = Mock()
    # The course notes list looks up each note's lecture and planned class;
    # none are stored here, as for a lecture recorded outside the plan.
    db.scalars.return_value = []
    # No lecture with the same transcript is stored (duplicate check).
    db.scalar.return_value = None
    user = SimpleNamespace(id=uuid4(), role=UserRole.TEACHER)
    course = SimpleNamespace(id=uuid4(), teacher_id=user.id)
    now = datetime.now(timezone.utc)
    content = {"title": "Transactions", "summary": "A unit of work.", "learning_objectives": [], "sections": [], "questions_and_answers": [], "revision_summary": None}
    note = SimpleNamespace(id=uuid4(), lecture_id=uuid4(), title="Transactions", content=content,
                           pdf_path=None, html_path=None, status=NoteStatus.DRAFT,
                           created_at=now, updated_at=now,
                           lecture=SimpleNamespace(course_id=course.id, transcript=SimpleNamespace(content="The original lecture", language="en")))
    def course_access(self, course_id, current):
        if current.id != course.teacher_id and current.role != UserRole.STUDENT:
            raise HTTPException(status_code=403, detail="Course access denied")
        if getattr(current, "enrolled", True) is False:
            raise HTTPException(status_code=403, detail="Course access denied")
        return course
    def teacher_access(self, course_id, current):
        if current.id != course.teacher_id or current.role != UserRole.TEACHER:
            raise HTTPException(status_code=403, detail="Course access denied")
        return course
    monkeypatch.setattr(CourseService, "get_course_for_user", course_access)
    monkeypatch.setattr(CourseService, "get_course", teacher_access)
    monkeypatch.setattr(notes.NoteService, "get_note", lambda self, id: note)
    monkeypatch.setattr(notes.NoteService, "get_lecture_note", lambda self, id: note)
    monkeypatch.setattr(notes.NoteService, "get_course_notes", lambda self, id: [note])
    monkeypatch.chdir(tmp_path)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: user
    return SimpleNamespace(app=app, client=TestClient(app), db=db, user=user, course=course, note=note, content=content)


def test_students_only_read_approved_materials(environment):
    e = environment
    e.user.role = UserRole.STUDENT
    assert e.client.get(f"/api/v1/notes/{e.note.id}").status_code == 404
    assert e.client.get(f"/api/v1/notes/course/{e.course.id}").json() == []
    e.note.status = NoteStatus.APPROVED
    assert e.client.get(f"/api/v1/notes/{e.note.id}").status_code == 200
    assert len(e.client.get(f"/api/v1/notes/course/{e.course.id}").json()) == 1
    e.user.enrolled = False
    assert e.client.get(f"/api/v1/notes/{e.note.id}").status_code == 403


def test_student_cannot_change_note_or_process_lecture(environment):
    e = environment
    e.user.role = UserRole.STUDENT
    e.note.status = NoteStatus.APPROVED
    assert e.client.put(f"/api/v1/notes/{e.note.id}", json={"status": "draft"}).status_code == 403
    assert e.client.post("/api/v1/lectures/transcript", json={"course_id": str(e.course.id), "transcript": "hello"}).status_code == 403
    assert e.client.post("/api/v1/lectures/upload", data={"course_id": str(e.course.id)}, files={"file": ("lecture.wav", b"audio")}).status_code == 403
    e.db.commit.assert_not_called()


def test_unrelated_teacher_cannot_access_material(environment):
    e = environment
    e.user.id = uuid4()
    assert e.client.get(f"/api/v1/notes/{e.note.id}").status_code == 403
    assert e.client.get(f"/api/v1/notes/{e.note.id}/download/pdf").status_code == 403
    assert e.client.get(f"/api/v1/lectures/{e.note.lecture_id}/transcript").status_code == 403


def test_all_processing_endpoints_require_authentication(environment):
    e = environment
    e.app.dependency_overrides.pop(get_current_user)
    for path, kwargs in [
        ("/api/v1/lectures/transcript", {"json": {"course_id": str(e.course.id), "transcript": "hello"}}),
        ("/api/v1/lectures/upload", {"data": {"course_id": str(e.course.id)}, "files": {"file": ("lecture.wav", b"audio")}}),
    ]:
        assert e.client.post(path, **kwargs).status_code in (401, 403)


def test_pdf_path_must_stay_in_output_directory(environment, tmp_path):
    e = environment
    external = tmp_path / "private.pdf"
    external.write_bytes(b"private")
    e.note.pdf_path = str(external)
    assert e.client.get(f"/api/v1/notes/{e.note.id}/download/pdf").status_code == 404
    folder = tmp_path / "outputs"
    folder.mkdir()
    pdf = folder / "notes.pdf"
    pdf.write_bytes(b"%PDF-test")
    e.note.pdf_path = str(pdf)
    response = e.client.get(f"/api/v1/notes/{e.note.id}/download/pdf")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.content == b"%PDF-test"


def test_admin_self_registration_is_rejected(environment):
    r = environment.client.post("/api/v1/auth/register", json={"email": "test@example.com", "full_name": "Test", "password": "test-password", "role": "admin"})
    assert r.status_code == 422


def test_student_cannot_create_course():
    db = Mock()
    with pytest.raises(HTTPException) as exc:
        CourseService(db).create_course(CourseCreate(name="Test", code="CS"), SimpleNamespace(role=UserRole.STUDENT))
    assert exc.value.status_code == 403
    db.commit.assert_not_called()


def test_review_invalidates_search_index(environment, monkeypatch):
    e = environment
    def update(self, note, title, content, status):
        note.status = status
        return note
    monkeypatch.setattr(notes.NoteService, "update_note", update)
    response = e.client.put(f"/api/v1/notes/{e.note.id}", json={"status": "approved"})
    assert response.status_code == 200
    assert response.json()["status"] == "approved"
    assert "DELETE FROM rag_chunks" in str(e.db.execute.call_args.args[0])
    e.db.commit.assert_called_once()


def test_transcript_processing_persists_verified_contract(environment, monkeypatch, tmp_path):
    e = environment
    debug, output = tmp_path / "debug_outputs", tmp_path / "outputs"
    debug.mkdir(); output.mkdir()
    monkeypatch.setattr(lectures, "DEBUG_DIR", debug)
    monkeypatch.setattr(lectures, "OUTPUT_DIR", output)
    monkeypatch.setattr(lectures, "generate_notes_from_transcript", lambda *args: e.content)
    monkeypatch.setattr(lectures, "generate_pdf", lambda *args: None)
    monkeypatch.setattr(lectures, "render_html", lambda *args: None)
    monkeypatch.setattr(lectures, "run_lecture_alignment", lambda lecture_id: None)
    lecture = SimpleNamespace(id=uuid4())
    service = Mock()
    service.create_lecture.return_value = lecture
    monkeypatch.setattr(lectures, "LectureService", lambda db: service)
    response = e.client.post("/api/v1/lectures/transcript", json={"course_id": str(e.course.id), "title": "Transactions", "transcript": "A transaction is a unit of work."})
    assert response.status_code == 200
    assert response.json()["status"] == "completed"
    assert response.json()["notes"]["title"] == "Transactions"
    service.save_transcript.assert_called_once()
    service.save_note.assert_called_once()
    service.mark_completed.assert_called_once_with(lecture)
    e.db.commit.assert_called_once()


def test_processing_failure_does_not_return_success(environment, monkeypatch, tmp_path):
    e = environment
    debug = tmp_path / "debug_outputs"; debug.mkdir()
    monkeypatch.setattr(lectures, "DEBUG_DIR", debug)
    monkeypatch.setattr(lectures, "generate_notes_from_transcript", Mock(side_effect=RuntimeError("Provider unavailable")))
    client = TestClient(e.app, raise_server_exceptions=False)
    response = client.post("/api/v1/lectures/transcript", json={"course_id": str(e.course.id), "transcript": "Original lecture text."})
    assert response.status_code == 500
    e.db.rollback.assert_called_once()
    e.db.commit.assert_not_called()


def test_edit_regenerates_files_and_returns_to_draft(environment, monkeypatch, tmp_path):
    e = environment
    e.note.status = NoteStatus.APPROVED
    def update(self, note, title, content, status):
        note.title = title or note.title
        note.content = content or note.content
        note.status = status
        return note
    monkeypatch.setattr(notes.NoteService, "update_note", update)
    content = {**e.content, "title": "Edited <lecture>", "summary": "A & B <script>alert('test')</script>"}
    response = e.client.put(f"/api/v1/notes/{e.note.id}", json={"title": content["title"], "content": content, "status": "approved"})
    assert response.status_code == 200
    assert response.json()["status"] == "draft"
    from pathlib import Path
    assert Path(e.note.pdf_path).read_bytes().startswith(b"%PDF")
    rendered = Path(e.note.html_path).read_text(encoding="utf-8")
    assert "<script>alert('test')</script>" not in rendered
    assert "&lt;script&gt;" in rendered
    assert "Edited &lt;lecture&gt;" in rendered


def test_audio_pipeline_saves_transcript_and_notes(environment, monkeypatch, tmp_path):
    e = environment
    folder = tmp_path / "uploads"; folder.mkdir()
    monkeypatch.setattr(lectures, "UPLOAD_DIR", folder)
    monkeypatch.setattr(lectures, "process_lecture", lambda path: {"transcript": "Original spoken lecture", "notes": e.content, "pdf": "outputs/test.pdf", "html": "outputs/test.html", "debug_folder": "debug_outputs/test"})
    monkeypatch.setattr(lectures, "run_lecture_alignment", lambda lecture_id: None)
    service = Mock(); lecture = SimpleNamespace(id=uuid4()); service.create_lecture.return_value = lecture
    monkeypatch.setattr(lectures, "LectureService", lambda db: service)
    response = e.client.post("/api/v1/lectures/upload", data={"course_id": str(e.course.id), "title": "Test lecture"}, files={"file": ("lecture.wav", b"test audio", "audio/wav")})
    assert response.status_code == 200
    assert response.json()["transcript"] == "Original spoken lecture"
    service.save_note.assert_called_once()
    service.save_transcript.assert_called_once()
    service.mark_completed.assert_called_once_with(lecture)
    saved = list(folder.iterdir())
    assert len(saved) == 1 and saved[0].name != "lecture.wav"
    assert saved[0].read_bytes() == b"test audio"


def test_upload_rejects_invalid_type_and_blank_transcript(environment):
    e = environment
    assert e.client.post("/api/v1/lectures/upload", data={"course_id": str(e.course.id)}, files={"file": ("lecture.exe", b"test")}).status_code == 422
    assert e.client.post("/api/v1/lectures/transcript", json={"course_id": str(e.course.id), "transcript": "   "}).status_code == 422
    e.db.commit.assert_not_called()


def test_syllabus_drafts_and_writes_are_owner_only(environment):
    e = environment
    document_id = uuid4()
    e.db.get.return_value = SimpleNamespace(course_id=e.course.id, confirmed_at=None)
    e.user.role = UserRole.STUDENT
    file = {"file": ("sample.txt", b"Unit I: Transactions")}
    assert e.client.post(f"/api/v1/courses/{e.course.id}/syllabus/upload", files=file).status_code == 403
    assert e.client.get(f"/api/v1/syllabus/{document_id}/preview").status_code == 403
    assert e.client.post(f"/api/v1/syllabus/{document_id}/confirm").status_code == 403
    assert e.client.get(f"/api/v1/lectures/{e.note.lecture_id}/syllabus-mapping").status_code == 404
    e.note.status = NoteStatus.APPROVED
    assert e.client.post(f"/api/v1/lectures/{e.note.lecture_id}/syllabus-mapping/retry").status_code == 403


def test_owner_can_queue_alignment_retry(environment, monkeypatch):
    e = environment
    e.note.lecture.id = e.note.lecture_id
    e.note.lecture.alignment_status = "failed"
    queued = Mock()
    monkeypatch.setattr(coverage, "run_lecture_alignment", queued)
    response = e.client.post(f"/api/v1/lectures/{e.note.lecture_id}/syllabus-mapping/retry")
    assert response.status_code == 202
    assert e.note.lecture.alignment_status == "pending"
    e.db.commit.assert_called_once()
    queued.assert_called_once_with(e.note.lecture_id)


def test_course_realignment_requires_owner_and_active_version(environment, monkeypatch):
    e = environment
    queued = Mock()
    lecture_ids = [uuid4(), uuid4()]
    monkeypatch.setattr(coverage, "run_lecture_alignment", queued)
    monkeypatch.setattr(coverage, "active_version", lambda db, course_id: None)
    monkeypatch.setattr(coverage, "queue_course_realignment", lambda db, course_id: lecture_ids)
    assert e.client.post(f"/api/v1/courses/{e.course.id}/syllabus/realign").status_code == 409
    queued.assert_not_called()

    monkeypatch.setattr(coverage, "active_version", lambda db, course_id: uuid4())
    response = e.client.post(f"/api/v1/courses/{e.course.id}/syllabus/realign")
    assert response.status_code == 202
    assert response.json() == {"status": "pending", "queued_lectures": 2}
    assert [call.args[0] for call in queued.call_args_list] == lecture_ids

    e.user.role = UserRole.STUDENT
    assert e.client.post(f"/api/v1/courses/{e.course.id}/syllabus/realign").status_code == 403


def test_student_progress_needs_course_access(environment, monkeypatch):
    e = environment
    e.user.role = UserRole.STUDENT
    monkeypatch.setattr(progress, "checked_version", lambda *_: None)
    monkeypatch.setattr(progress, "student_progress", lambda db, user, course_id, version: {
        "course_id": course_id, "syllabus_document_id": version,
        "teaching": {"total_topics": 1, "covered": 1, "partially_covered": 0, "mentioned": 0,
                     "not_covered": 0, "coverage_percentage": 100.0},
        "mastery": {"total_topics": 1, "mastered": 0, "developing": 0, "struggling": 0,
                    "unassessed": 1, "assessed_topics": 0, "quiz_accuracy": None,
                    "recall_accuracy": None, "answered": 0, "reviews": 0},
        "units": [],
    })
    body = e.client.get(f"/api/v1/courses/{e.course.id}/student-progress")
    assert body.status_code == 200
    # Teaching coverage of 100% never implies the student has mastered anything.
    assert body.json()["teaching"]["coverage_percentage"] == 100.0
    assert body.json()["mastery"]["unassessed"] == 1
    assert body.json()["mastery"]["mastered"] == 0

    e.user.enrolled = False
    assert e.client.get(f"/api/v1/courses/{e.course.id}/student-progress").status_code == 403
    assert e.client.get(f"/api/v1/courses/{e.course.id}/revision-plan").status_code == 403
    assert e.client.get(f"/api/v1/courses/{e.course.id}/syllabus/continuity").status_code == 403


TEACHING = {"total_topics": 1, "covered": 1, "partially_covered": 0, "mentioned": 0,
            "not_covered": 0, "coverage_percentage": 100.0}
EMPTY_MASTERY = {"total_topics": 1, "assessed_topics": 0,
                 "categories": {"not_assessed": 1, "insufficient_evidence": 0,
                                "learning": 0, "developing": 0, "proficient": 0,
                                "strong": 0},
                 "average_estimated_mastery": None, "average_confidence": None,
                 "attempts": 0, "correct": 0, "distinct_questions": 0,
                 "due_for_review": 0}


def stub_mastery(monkeypatch, seen):
    monkeypatch.setattr(mastery_api, "checked_version", lambda *_: None)

    def overview(db, user, course_id, version):
        seen.append(user.id)
        return {"course_id": course_id, "syllabus_document_id": version,
                "computed_at": datetime.now(timezone.utc), "teaching": TEACHING,
                "mastery": EMPTY_MASTERY,
                "evidence_coverage": {"answered_questions": 0, "mapped_questions": 0,
                                      "unmapped_questions": 0},
                "unattributed_attempts": 0, "thresholds": {}, "units": []}

    monkeypatch.setattr(mastery_api, "mastery_overview", overview)
    return overview


def test_a_student_reads_only_their_own_mastery(environment, monkeypatch):
    e = environment
    e.user.role = UserRole.STUDENT
    seen = []
    stub_mastery(monkeypatch, seen)
    body = e.client.get(f"/api/v1/courses/{e.course.id}/mastery")
    assert body.status_code == 200
    # The service is asked about the token holder, and nothing else can be named:
    # no route here takes a student identifier at all.
    assert seen == [e.user.id]
    paths = [route.path for route in mastery_api.router.routes]
    assert not any("user" in path or "student" in path for path in paths)
    assert body.json()["teaching"]["coverage_percentage"] == 100.0
    # A fully taught course still reports nothing mastered.
    assert body.json()["mastery"]["categories"]["not_assessed"] == 1
    assert body.json()["mastery"]["average_estimated_mastery"] is None

    e.user.enrolled = False
    for path in ("mastery", "mastery/revision-queue", f"mastery/topics/{uuid4()}"):
        assert e.client.get(f"/api/v1/courses/{e.course.id}/{path}").status_code == 403


def test_only_the_owning_teacher_sees_cohort_insights(environment, monkeypatch):
    e = environment
    monkeypatch.setattr(mastery_api, "checked_version", lambda *_: None)
    monkeypatch.setattr(mastery_api, "cohort_insights", lambda db, course, version: {
        "course_id": course.id, "syllabus_document_id": version,
        "generated_at": datetime.now(timezone.utc), "students_enrolled": 4,
        "minimum_sample_size": 3, "teaching": TEACHING, "topics": []})
    monkeypatch.setattr(mastery_api, "course_question_mappings",
                        lambda db, course_id, status=None: {
                            "course_id": course_id, "total_questions": 0,
                            "authoritative": 0, "provisional": 0, "rejected": 0,
                            "unmapped": 0, "items": []})
    assert e.client.get(f"/api/v1/courses/{e.course.id}/mastery/insights").status_code == 200
    assert e.client.get(f"/api/v1/courses/{e.course.id}/question-mappings").status_code == 200

    # A student, including one enrolled in the course, cannot read the class view or
    # change what a question is attributed to.
    e.user.role = UserRole.STUDENT
    assert e.client.get(f"/api/v1/courses/{e.course.id}/mastery/insights").status_code == 403
    assert e.client.get(f"/api/v1/courses/{e.course.id}/question-mappings").status_code == 403
    assert e.client.post(
        f"/api/v1/courses/{e.course.id}/question-mappings/{uuid4()}/0",
        json={"topic_id": str(uuid4())}).status_code == 403
    assert e.client.post(
        f"/api/v1/courses/{e.course.id}/question-mappings/backfill").status_code == 403


def test_course_notes_carry_their_lecture_and_planned_class(environment):
    e = environment
    e.user.role = UserRole.STUDENT
    e.note.status = NoteStatus.APPROVED
    class_id = uuid4()
    recorded = datetime(2026, 12, 2, 9, 0, tzinfo=timezone.utc)
    lecture = SimpleNamespace(id=e.note.lecture_id, title="Class 2 recording",
                              created_at=recorded, planned_class_id=class_id)
    planned = SimpleNamespace(id=class_id, sequence=2, title="Scalability",
                              scheduled_on=recorded.date())
    e.db.scalars.side_effect = [[lecture], [planned]]
    [item] = e.client.get(f"/api/v1/notes/course/{e.course.id}").json()
    assert item["lecture_title"] == "Class 2 recording"
    assert item["class_sequence"] == 2
    assert item["class_title"] == "Scalability"
    assert item["class_date"] == "2026-12-02"
    assert item["lecture_recorded_at"].startswith("2026-12-02")


def _stub_transcript_pipeline(e, monkeypatch, tmp_path, notes=None):
    debug, output = tmp_path / "debug_outputs", tmp_path / "outputs"
    debug.mkdir(exist_ok=True); output.mkdir(exist_ok=True)
    monkeypatch.setattr(lectures, "DEBUG_DIR", debug)
    monkeypatch.setattr(lectures, "OUTPUT_DIR", output)
    monkeypatch.setattr(lectures, "generate_notes_from_transcript", notes or (lambda *args: e.content))
    monkeypatch.setattr(lectures, "generate_pdf", lambda *args: None)
    monkeypatch.setattr(lectures, "render_html", lambda *args: None)
    monkeypatch.setattr(lectures, "run_lecture_alignment", lambda lecture_id: None)
    service = Mock()
    service.create_lecture.return_value = SimpleNamespace(id=uuid4())
    monkeypatch.setattr(lectures, "LectureService", lambda db: service)
    return service


def test_a_transcript_already_in_the_course_is_not_processed_again(environment, monkeypatch, tmp_path):
    e = environment
    generate = Mock(return_value=e.content)
    service = _stub_transcript_pipeline(e, monkeypatch, tmp_path, notes=generate)
    e.db.scalar.return_value = "Transactions"  # an existing lecture's title
    response = e.client.post("/api/v1/lectures/transcript", json={"course_id": str(e.course.id), "transcript": "A transaction is a unit of work."})
    assert response.status_code == 409
    assert '"Transactions"' in response.json()["detail"]
    generate.assert_not_called()
    service.create_lecture.assert_not_called()


def test_the_same_transcript_submitted_twice_at_once_is_processed_once(environment, monkeypatch, tmp_path):
    import threading
    e = environment
    started, release = threading.Event(), threading.Event()
    def slow_notes(*args):
        started.set()
        release.wait(5)
        return e.content
    service = _stub_transcript_pipeline(e, monkeypatch, tmp_path, notes=slow_notes)
    body = {"course_id": str(e.course.id), "transcript": "A transaction is a unit of work."}
    first = {}
    worker = threading.Thread(target=lambda: first.setdefault("r", e.client.post("/api/v1/lectures/transcript", json=body)))
    worker.start()
    assert started.wait(5)
    second = e.client.post("/api/v1/lectures/transcript", json=body)
    release.set(); worker.join(5)
    assert second.status_code == 409
    assert "already being processed" in second.json()["detail"]
    assert first["r"].status_code == 200
    assert service.create_lecture.call_count == 1
    # Once the first run finishes, the claim is released.
    from app.services import lecture_submissions
    assert not lecture_submissions._in_flight


def test_a_refused_upload_leaves_no_file_behind(environment, monkeypatch, tmp_path):
    e = environment
    folder = tmp_path / "uploads"; folder.mkdir()
    monkeypatch.setattr(lectures, "UPLOAD_DIR", folder)
    response = e.client.post("/api/v1/lectures/upload", data={"course_id": str(e.course.id)}, files={"file": ("lecture.wav", b"", "audio/wav")})
    assert response.status_code == 422
    assert list(folder.iterdir()) == []
