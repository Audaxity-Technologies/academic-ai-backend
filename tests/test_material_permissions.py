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
from app.services.storage import get_storage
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


def test_a_transcript_is_saved_and_queued_without_waiting_for_its_notes(environment, monkeypatch, tmp_path):
    # Notes take minutes; the request only stores the transcript and answers 202,
    # so no proxy timeout can cut it off mid-way.
    e = environment
    service, queued = _stub_submission(e, monkeypatch, tmp_path)
    response = e.client.post("/api/v1/lectures/transcript", json={"course_id": str(e.course.id), "title": "Transactions", "transcript": "A transaction is a unit of work."})
    assert response.status_code == 202
    body = response.json()
    lecture = service.create_lecture.return_value
    assert body["status"] == "processing" and body["lecture_id"] == str(lecture.id)
    service.save_transcript.assert_called_once()
    service.save_note.assert_not_called()
    e.db.commit.assert_called_once()
    assert [lecture_id for lecture_id, _ in queued] == [lecture.id]


def test_a_failed_run_says_why_and_is_not_aligned(monkeypatch, tmp_path):
    from app.ai.llm.llm_client import PROVIDERS_UNAVAILABLE_MESSAGE, ProvidersUnavailable
    from app.core.constants import LectureStatus
    from app.services import lecture_processing
    lecture, db, service, aligned = _processing_world(monkeypatch, tmp_path)
    monkeypatch.setattr(lecture_processing, "generate_notes_from_transcript",
                        Mock(side_effect=ProvidersUnavailable("every provider failed")))
    lecture_processing.process(db, lecture.id)
    assert lecture.status == LectureStatus.FAILED
    # An outage is named as one, so the teacher waits rather than blames the input.
    assert lecture.processing_error == PROVIDERS_UNAVAILABLE_MESSAGE
    service.save_note.assert_not_called()
    db.rollback.assert_called_once()
    assert aligned == []


def test_the_background_run_saves_the_notes_then_aligns(monkeypatch, tmp_path):
    from app.core.constants import LectureStatus
    from app.services import lecture_processing
    lecture, db, service, aligned = _processing_world(monkeypatch, tmp_path)
    content = {"title": "Transactions", "summary": "A unit of work.", "learning_objectives": [],
               "sections": [{"heading": "What a transaction is", "body": "A unit of work that either all happens or none of it does."}],
               "questions_and_answers": [], "revision_summary": None}
    monkeypatch.setattr(lecture_processing, "generate_notes_from_transcript", lambda *args: content)
    lecture_processing.process(db, lecture.id)
    service.save_note.assert_called_once()
    assert service.save_note.call_args.kwargs["content"] == content
    assert lecture.status == LectureStatus.COMPLETED
    assert lecture.alignment_status == "pending" and lecture.processing_error is None
    db.commit.assert_called()
    assert aligned == [lecture.id]


def test_notes_with_nothing_to_read_are_recorded_as_a_failure(monkeypatch, tmp_path):
    """A model that refuses to invent a lecture must not read as a finished one.

    Given a garbled transcript the model does the right thing: it returns a note
    whose body is empty and whose summary explains why. That used to be saved and
    the lecture marked COMPLETED, so the teacher's dashboard said "Notes ready"
    for a lecture that produced nothing and the retry button never appeared.
    """
    from app.core.constants import LectureStatus
    from app.services import lecture_processing
    lecture, db, service, aligned = _processing_world(monkeypatch, tmp_path)
    refusal = {"title": "Invalid Lecture Transcript",
               "summary": "The transcript is corrupted and cannot be turned into notes.",
               "learning_objectives": [], "sections": [], "questions_and_answers": [],
               "revision_summary": None}
    monkeypatch.setattr(lecture_processing, "generate_notes_from_transcript",
                        lambda *args: refusal)
    lecture_processing.process(db, lecture.id)
    assert lecture.status == LectureStatus.FAILED
    assert lecture.processing_error == lecture_processing.TRANSCRIPT_UNUSABLE
    # Nothing a student could read was stored, and alignment never ran.
    service.save_note.assert_not_called()
    assert aligned == []


def test_the_notes_name_a_lecture_the_teacher_did_not_name(monkeypatch, tmp_path):
    """A browser recording's file name is a hash; the notes' title is a name."""
    from app.core.constants import UNTITLED_LECTURE
    from app.services import lecture_processing
    lecture, db, service, aligned = _processing_world(monkeypatch, tmp_path)
    lecture.title = UNTITLED_LECTURE
    content = {"title": "Rolling motion", "summary": "", "learning_objectives": [],
               "sections": [{"heading": "Rolling", "body": "Without slipping."}],
               "questions_and_answers": [], "revision_summary": None}
    monkeypatch.setattr(lecture_processing, "generate_notes_from_transcript", lambda *args: content)
    lecture_processing.process(db, lecture.id)
    assert lecture.title == "Rolling motion"


def test_a_title_the_teacher_typed_is_never_overwritten(monkeypatch, tmp_path):
    from app.services import lecture_processing
    lecture, db, service, aligned = _processing_world(monkeypatch, tmp_path)
    lecture.title = "Week 4: rotational motion"
    content = {"title": "Rolling motion", "summary": "", "learning_objectives": [],
               "sections": [{"heading": "Rolling", "body": "Without slipping."}],
               "questions_and_answers": [], "revision_summary": None}
    monkeypatch.setattr(lecture_processing, "generate_notes_from_transcript", lambda *args: content)
    lecture_processing.process(db, lecture.id)
    assert lecture.title == "Week 4: rotational motion"


def test_the_background_entry_point_always_gives_the_claim_back(monkeypatch):
    from contextlib import nullcontext
    from app.services import lecture_processing, lecture_submissions
    monkeypatch.setattr("app.database.session.SessionLocal", lambda: nullcontext(Mock()))
    monkeypatch.setattr(lecture_processing, "process", Mock(side_effect=RuntimeError("boom")))
    course_id, digest = uuid4(), "digest"
    key = lecture_submissions.hold(course_id, digest)
    lecture_processing.run_lecture_processing(uuid4(), key)
    # Given back, so the same submission can be made again rather than being
    # refused forever by a claim nobody holds.
    lecture_submissions.hold(course_id, digest)


def test_a_lecture_left_processing_by_a_restart_becomes_a_failure_to_retry():
    from datetime import timedelta
    from app.core.constants import LectureStatus
    from app.services import lecture_processing
    def lecture(updated_at):
        return SimpleNamespace(id=uuid4(), status=LectureStatus.PROCESSING,
                               processing_error=None, updated_at=updated_at)
    db = Mock()
    orphan = lecture(lecture_processing.STARTED_AT - timedelta(minutes=1))
    assert lecture_processing.reclaim_if_orphaned(db, orphan) is True
    assert orphan.status == LectureStatus.FAILED
    assert orphan.processing_error == lecture_processing.INTERRUPTED
    # Submitted to this process and not started yet: left alone.
    fresh = lecture(datetime.now(timezone.utc))
    assert lecture_processing.reclaim_if_orphaned(db, fresh) is False
    assert fresh.status == LectureStatus.PROCESSING
    # Being worked on here: left alone, however long ago it was submitted.
    running = lecture(lecture_processing.STARTED_AT - timedelta(minutes=1))
    lecture_processing._running.add(running.id)
    try:
        assert lecture_processing.reclaim_if_orphaned(db, running) is False
    finally:
        lecture_processing._running.discard(running.id)


def test_the_teacher_can_follow_a_lecture_s_processing(environment):
    from app.core.constants import LectureSourceType, LectureStatus
    e = environment
    now = datetime.now(timezone.utc)
    lecture = SimpleNamespace(
        id=uuid4(), course_id=e.course.id, title="Transactions",
        source_type=LectureSourceType.TRANSCRIPT, source_path=None, transcript_path=None,
        pdf_path=None, html_path=None, debug_path=None, language=None,
        status=LectureStatus.FAILED, processing_error="The AI service is busy.",
        created_at=now, updated_at=now)
    e.db.get.return_value = lecture
    e.db.scalar.return_value = None
    body = e.client.get(f"/api/v1/lectures/{lecture.id}").json()
    assert body["status"] == "failed"
    assert body["processing_error"] == "The AI service is busy."
    assert body["note_id"] is None
    e.user.role = UserRole.STUDENT
    assert e.client.get(f"/api/v1/lectures/{lecture.id}").status_code == 403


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
    # pdf_path and html_path hold storage keys now, not filesystem paths, so the
    # revision is read back through the same seam the download endpoint uses.
    from app.services.storage import get_storage

    store = get_storage()
    assert store.get(e.note.pdf_path).startswith(b"%PDF")
    rendered = store.get(e.note.html_path).decode("utf-8")
    assert "<script>alert('test')</script>" not in rendered
    assert "&lt;script&gt;" in rendered
    assert "Edited &lt;lecture&gt;" in rendered


def test_an_upload_is_stored_and_queued(environment, monkeypatch, tmp_path):
    from app.core.constants import LectureSourceType
    e = environment
    from app.services.storage import get_storage

    service, queued = _stub_submission(e, monkeypatch, tmp_path)
    response = e.client.post("/api/v1/lectures/upload", data={"course_id": str(e.course.id), "title": "Test lecture"}, files={"file": ("lecture.wav", b"test audio", "audio/wav")})
    assert response.status_code == 202
    assert response.json()["status"] == "processing"
    assert service.create_lecture.call_args.kwargs["source_type"] == LectureSourceType.AUDIO
    assert len(queued) == 1
    # source_path holds a storage key now. The recording is kept under a generated
    # name, never under the one the browser sent, and the bytes are intact.
    key = service.create_lecture.call_args.kwargs["source_path"]
    assert key.endswith(".wav") and "lecture.wav" not in key
    assert key.startswith("institutions/")
    assert get_storage().get(key) == b"test audio"


def test_the_background_run_transcribes_audio_and_saves_both(monkeypatch, tmp_path):
    from app.core.constants import LectureSourceType, LectureStatus
    from app.services import lecture_processing
    lecture, db, service, aligned = _processing_world(monkeypatch, tmp_path)
    lecture.source_type = LectureSourceType.AUDIO
    lecture.source_path = "recordings/lecture.wav"
    # The recording has to be in the store for processing to fetch it, even though
    # the pipeline itself is stubbed below.
    get_storage().put(lecture.source_path, b"audio")
    content = {"title": "Spoken", "summary": "", "learning_objectives": [],
               "sections": [{"heading": "Spoken point", "body": "What the lecturer said."}],
               "questions_and_answers": [], "revision_summary": None}
    monkeypatch.setattr(lecture_processing, "process_lecture", lambda path, topic_hints=None: {
        "transcript": "Original spoken lecture", "notes": content, "pdf": "outputs/test.pdf",
        "html": "outputs/test.html", "debug_folder": "debug_outputs/test"})
    lecture_processing.process(db, lecture.id)
    assert service.save_transcript.call_args.kwargs["content"] == "Original spoken lecture"
    service.save_note.assert_called_once()
    assert lecture.debug_path == "debug_outputs/test"
    assert lecture.status == LectureStatus.COMPLETED
    assert aligned == [lecture.id]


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


def _stub_submission(e, monkeypatch, tmp_path, release_claims=True):
    """The submitting routes, with processing replaced by a record of what was queued."""
    from app.services import lecture_submissions
    debug = tmp_path / "debug_outputs"
    debug.mkdir(exist_ok=True)
    monkeypatch.setattr(lectures, "DEBUG_DIR", debug)
    service = Mock()
    service.create_lecture.return_value = SimpleNamespace(id=uuid4(), debug_path=None)
    monkeypatch.setattr(lectures, "LectureService", lambda db: service)
    queued = []
    # The route no longer calls the processing function: it hands the lecture to
    # `enqueue_lecture`, which runs it here or puts it on the queue depending on
    # whether this deployment has one. Standing in for that is the right seam.
    def queue(background_tasks, lecture_id, claim_key=None):
        queued.append((lecture_id, claim_key))
        if release_claims and claim_key is not None:
            lecture_submissions.release(claim_key)
        return "in-process"
    monkeypatch.setattr(lectures, "enqueue_lecture", queue)
    # These tests are about storing and queueing a submission. The separate
    # question of whether the class was told it is recorded has its own gate and
    # its own tests (`test_recording_consent.py`), including one that asserts a
    # submission is refused without it; here the class has been told.
    monkeypatch.setattr(lectures.RecordingConsentService, "require_notice",
                        lambda self, course_id: None)
    return service, queued


def _processing_world(monkeypatch, tmp_path):
    """A submitted transcript lecture and the background run's collaborators."""
    from app.core.constants import LectureSourceType, LectureStatus
    from app.services import lecture_processing
    lecture = SimpleNamespace(id=uuid4(), status=LectureStatus.PROCESSING,
                              source_type=LectureSourceType.TRANSCRIPT, source_path=None,
                              debug_path=str(tmp_path / "debug"), title="Transactions",
                              processing_error=None, alignment_status=None)
    db = Mock()
    db.get.return_value = lecture
    db.scalar.return_value = SimpleNamespace(content="A transaction is a unit of work.")
    service = Mock()
    service.mark_completed.side_effect = lambda item: setattr(item, "status", LectureStatus.COMPLETED)
    monkeypatch.setattr(lecture_processing, "LectureService", lambda db: service)
    output = tmp_path / "outputs"; output.mkdir(exist_ok=True)
    monkeypatch.setattr(lecture_processing, "OUTPUT_DIR", output)
    monkeypatch.setattr(lecture_processing, "generate_pdf", lambda *args: None)
    monkeypatch.setattr(lecture_processing, "render_html", lambda *args: None)
    aligned = []
    monkeypatch.setattr(lecture_processing, "run_lecture_alignment", aligned.append)
    return lecture, db, service, aligned


def test_a_transcript_already_in_the_course_is_not_processed_again(environment, monkeypatch, tmp_path):
    e = environment
    service, queued = _stub_submission(e, monkeypatch, tmp_path)
    e.db.scalar.return_value = "Transactions"  # an existing lecture's title
    response = e.client.post("/api/v1/lectures/transcript", json={"course_id": str(e.course.id), "transcript": "A transaction is a unit of work."})
    assert response.status_code == 409
    assert '"Transactions"' in response.json()["detail"]
    service.create_lecture.assert_not_called()
    assert queued == []


def test_the_same_transcript_is_not_queued_twice_while_its_notes_are_made(environment, monkeypatch, tmp_path):
    from app.services import lecture_submissions
    e = environment
    # The first run is still going: its claim is not given back yet.
    service, queued = _stub_submission(e, monkeypatch, tmp_path, release_claims=False)
    body = {"course_id": str(e.course.id), "transcript": "A transaction is a unit of work."}
    assert e.client.post("/api/v1/lectures/transcript", json=body).status_code == 202
    second = e.client.post("/api/v1/lectures/transcript", json=body)
    assert second.status_code == 409
    assert "already being processed" in second.json()["detail"]
    assert service.create_lecture.call_count == 1
    # When the run ends it gives the claim back, and nothing stays held.
    lecture_submissions.release(queued[0][1])
    third = e.client.post("/api/v1/lectures/transcript", json=body)
    assert third.status_code != 409


def test_a_class_that_was_never_told_cannot_be_recorded(environment, monkeypatch, tmp_path):
    """The gate, through the route rather than the service.

    The service refusing is worth nothing if the endpoint never asks it, and
    every other submission test here stubs the gate out — so one test has to
    leave it in place and watch a real submission bounce off it.
    """
    e = environment
    store = tmp_path / "storage"

    response = e.client.post(
        "/api/v1/lectures/upload",
        data={"course_id": str(e.course.id)},
        files={"file": ("lecture.wav", b"audio bytes", "audio/wav")})

    assert response.status_code == 409
    assert "has not been told" in response.json()["detail"]
    # And nothing was kept while being refused: the consent gate runs before a byte
    # reaches the store.
    assert not store.exists() or list(store.rglob("*.wav")) == []


def test_a_refused_upload_leaves_no_file_behind(environment, monkeypatch, tmp_path):
    e = environment
    store = tmp_path / "storage"
    # The refusal under test is the empty file, not the consent gate.
    monkeypatch.setattr(lectures.RecordingConsentService, "require_notice",
                        lambda self, course_id: None)
    response = e.client.post("/api/v1/lectures/upload", data={"course_id": str(e.course.id)}, files={"file": ("lecture.wav", b"", "audio/wav")})
    assert response.status_code == 422
    # Neither a stored object nor a stray temporary file survives the refusal.
    assert not store.exists() or list(store.rglob("*.wav")) == []


def _failed_lecture(e, source_type, **extra):
    from app.core.constants import LectureStatus
    fields = dict(id=uuid4(), course_id=e.course.id, title="Transactions",
                  source_type=source_type, source_path=None,
                  status=LectureStatus.FAILED, processing_error="The AI service is busy.",
                  planned_class_id=None, transcript=SimpleNamespace(content="Saved"),
                  updated_at=datetime.now(timezone.utc))
    fields.update(extra)
    lecture = SimpleNamespace(**fields)
    e.db.get.return_value = lecture
    return lecture


def test_a_failed_transcript_lecture_is_queued_again(environment, monkeypatch, tmp_path):
    from app.core.constants import LectureSourceType, LectureStatus
    e = environment
    _, queued = _stub_submission(e, monkeypatch, tmp_path)
    lecture = _failed_lecture(e, LectureSourceType.TRANSCRIPT)
    response = e.client.post(f"/api/v1/lectures/{lecture.id}/retry")
    assert response.status_code == 202, response.text
    assert response.json()["status"] == "processing"
    assert lecture.status == LectureStatus.PROCESSING and lecture.processing_error is None
    assert [lecture_id for lecture_id, _ in queued] == [lecture.id]


def test_a_failed_recording_is_retried_only_while_its_file_is_kept(environment, monkeypatch, tmp_path):
    from app.core.constants import LectureSourceType
    e = environment
    _, queued = _stub_submission(e, monkeypatch, tmp_path)
    from app.services.storage import get_storage

    key = "institutions/independent/courses/c/recordings/lecture.webm"
    lecture = _failed_lecture(e, LectureSourceType.AUDIO, source_path=key, transcript=None)
    gone = e.client.post(f"/api/v1/lectures/{lecture.id}/retry")
    assert gone.status_code == 409 and "no longer stored" in gone.json()["detail"]
    # Once the recording is back in the store, the retry is allowed again.
    get_storage().put(key, b"audio")
    assert e.client.post(f"/api/v1/lectures/{lecture.id}/retry").status_code == 202
    assert len(queued) == 1


def test_only_a_failed_lecture_of_your_own_can_be_retried(environment, monkeypatch, tmp_path):
    from app.core.constants import LectureSourceType, LectureStatus
    e = environment
    _, queued = _stub_submission(e, monkeypatch, tmp_path)
    lecture = _failed_lecture(e, LectureSourceType.TRANSCRIPT, status=LectureStatus.COMPLETED)
    assert e.client.post(f"/api/v1/lectures/{lecture.id}/retry").status_code == 409
    lecture.status = LectureStatus.FAILED
    e.user.role = UserRole.STUDENT
    assert e.client.post(f"/api/v1/lectures/{lecture.id}/retry").status_code == 403
    assert queued == []


def test_an_audio_lecture_is_transcribed_with_its_planned_topics(monkeypatch, tmp_path):
    from app.core.constants import LectureSourceType
    from app.services import lecture_processing
    lecture, db, service, aligned = _processing_world(monkeypatch, tmp_path)
    lecture.source_type = LectureSourceType.AUDIO
    lecture.source_path = "recordings/planned.wav"
    get_storage().put(lecture.source_path, b"audio")
    lecture.planned_class_id = uuid4()
    db.scalars.return_value.all.return_value = ["Reflexive pronouns", "Intensive pronouns"]
    seen = {}

    def fake_pipeline(path, topic_hints=None):
        seen["hints"] = topic_hints
        return {"transcript": "t", "language": "en", "segments": [], "notes": {"title": "T"},
                "pdf": "p", "html": "h", "debug_folder": str(tmp_path / "d")}

    monkeypatch.setattr(lecture_processing, "process_lecture", fake_pipeline)
    lecture_processing.process(db, lecture.id)
    assert seen["hints"] == ["Reflexive pronouns", "Intensive pronouns"]


def test_a_lecture_outside_a_planned_class_gets_no_hints_and_lookup_failures_are_harmless():
    from app.services import lecture_processing
    db = Mock()
    assert lecture_processing.planned_topic_titles(db, SimpleNamespace(id=uuid4(), planned_class_id=None)) == []
    db.scalars.side_effect = RuntimeError("db down")
    assert lecture_processing.planned_topic_titles(db, SimpleNamespace(id=uuid4(), planned_class_id=uuid4())) == []
