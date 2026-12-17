"""Where one person's work has to reach another's screen.

From the December 2026 audit: an announced test that never reached the student's home
page, a count of flashcards linking to a page without any, a syllabus uploaded to the
wrong course in silence, and an institution that could count lectures and not see them.
"""
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.constants import LectureSourceType, LectureStatus, NoteStatus, UserRole
from app.database.base import Base
from app.models.announcement import Announcement
from app.models.course import Course
from app.models.lecture import Lecture
from app.models.note import Note
from app.models.syllabus_document import SyllabusDocument
from app.models.user import User
from app.services import course_oversight_service as oversight
from app.services import student_dashboard_service as dash
from app.services import syllabus_document_service as syllabus

TODAY = date(2026, 12, 17)


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:", poolclass=StaticPool)
    Base.metadata.create_all(engine, tables=[Base.metadata.tables[name] for name in (
        "users", "courses", "course_students", "syllabus_documents", "syllabus_units",
        "syllabus_topics", "teaching_plans", "planned_classes", "lectures", "notes",
        "syllabus_mappings", "announcements", "transcripts")])
    session = sessionmaker(bind=engine, autoflush=False)()
    yield session
    session.close()
    engine.dispose()


@pytest.fixture
def course(db):
    teacher = User(id=uuid4(), email="t@x.example", password_hash="x",
                   full_name="Asha Rao", role=UserRole.TEACHER, is_active=True)
    row = Course(id=uuid4(), name="Physics", code="PHY", teacher_id=teacher.id,
                 is_active=True)
    db.add_all([teacher, row])
    db.commit()
    return row


def _announce(db, course, text, **values):
    values.setdefault("status", "published")
    values.setdefault("approved_at", datetime(2026, 12, 16, tzinfo=UTC))
    db.add(Announcement(id=uuid4(), course_id=course.id, source="teacher",
                        text=text, **{"kind": "test", **values}))
    db.commit()


# ---- announcements on the student's home page -------------------------------------


def test_only_current_and_approved_announcements_reach_home(db, course):
    _announce(db, course, "Test on Friday", happens_on=TODAY + timedelta(days=1))
    _announce(db, course, "Bring the manual", kind="bring")
    _announce(db, course, "Unapproved", status="pending")
    _announce(db, course, "Yesterday's test", happens_on=TODAY - timedelta(days=1))
    _announce(db, course, "Long ago", approved_at=datetime(2026, 11, 1, tzinfo=UTC))
    told = dash.announcements(db, [course.id], TODAY)
    assert [item["text"] for item in told] == ["Test on Friday", "Bring the manual"]
    assert told[0]["days_remaining"] == 1


def test_a_student_in_no_course_is_told_nothing(db, course):
    _announce(db, course, "Test on Friday", happens_on=TODAY)
    assert dash.announcements(db, [], TODAY) == []


def test_a_dated_test_joins_the_students_own_deadlines_in_order(db, course):
    _announce(db, course, "Unit test", happens_on=TODAY + timedelta(days=2))
    _announce(db, course, "Room change", kind="schedule", happens_on=TODAY)
    own = [{"goal_id": uuid4(), "title": "Finals", "deadline": TODAY + timedelta(days=9)}]
    merged = dash.with_announced(own, dash.announcements(db, [course.id], TODAY), TODAY)
    assert [item["title"] for item in merged] == ["Unit test", "Finals"]
    assert merged[0]["goal_id"] is None


# ---- syllabus guards ---------------------------------------------------------------


def _mismatch(subject, name, *, code=None, ours="X1"):
    return syllabus.subject_mismatch(
        SimpleNamespace(subject_name=subject, course_code=code),
        SimpleNamespace(name=name, code=ours))


def test_a_syllabus_for_another_subject_is_questioned():
    assert "Operating Systems" in _mismatch("Operating Systems", "Physics (Demo)")


@pytest.mark.parametrize("subject,name", [
    ("Database Systems", "Database Management Systems"),
    ("Database Management Systems", "DBMS"),
    ("OS", "Operating Systems Lab"),
    (None, "Physics"),
    ("Introduction to the Course", "Physics"),
])
def test_names_that_may_agree_are_left_alone(subject, name):
    assert _mismatch(subject, name) is None


def test_a_matching_course_code_settles_it():
    assert _mismatch("Operating Systems", "Physics", code="BCSE 303L",
                     ours="bcse303l") is None


def _confirmed(db, course, topics):
    document = SyllabusDocument(
        id=uuid4(), course_id=course.id, original_filename="os.pdf", file_path="k.pdf",
        file_type="pdf", version=1, is_active=True, parsing_status="completed",
        confirmed_at=datetime.now(UTC), parsing_report={"pages_processed": 1,
                                                        "warnings": []},
        hierarchy={"units": [{"title": "Memory", "topics": topics}]})
    db.add(document)
    db.commit()
    return document


def test_splitting_again_drafts_a_new_version_and_keeps_the_old(db, course):
    old = _confirmed(db, course, [{
        "title": "Content", "description": "Paging - Segmentation - Demand Paging - TLB"}])
    before = dict(old.hierarchy)
    draft = syllabus.SyllabusDocumentService(db).split_again(old)
    titles = [node["title"] for node in draft.hierarchy["units"][0]["topics"]]
    assert titles == ["Paging", "Segmentation", "Demand Paging", "TLB"]
    assert draft.version == 2 and not draft.is_active and draft.confirmed_at is None
    assert old.is_active and old.hierarchy == before


def test_there_is_nothing_to_split_in_a_good_syllabus(db, course):
    old = _confirmed(db, course, [{"title": "Paging"}, {"title": "Segmentation"}])
    with pytest.raises(ValueError, match="already"):
        syllabus.SyllabusDocumentService(db).split_again(old)


# ---- what an institution can read ---------------------------------------------------


def _lecture(db, course, title, status):
    lecture = Lecture(id=uuid4(), course_id=course.id, title=title,
                      source_type=list(LectureSourceType)[0],
                      status=LectureStatus.COMPLETED,
                      created_at=datetime(2026, 12, 10, tzinfo=UTC))
    db.add_all([lecture, Note(id=uuid4(), lecture_id=lecture.id, title=title,
                              content={"summary": f"About {title}"}, status=status)])
    db.commit()
    return lecture


def test_oversight_lists_every_lecture_and_withholds_the_words_of_a_draft(
        db, course, monkeypatch):
    monkeypatch.setattr(oversight, "_scoped_courses", lambda db, context: [course])
    published = _lecture(db, course, "Torque", NoteStatus.APPROVED)
    draft = _lecture(db, course, "Gravity", NoteStatus.DRAFT)
    rows = {row["lecture_id"]: row for row in
            oversight.course_teaching(db, None, course.id)["lectures"]}
    assert rows[published.id]["status"] == "published"
    assert rows[published.id]["summary"] == "About Torque"
    assert rows[draft.id]["status"] == "waiting" and rows[draft.id]["summary"] is None
    assert oversight.published_notes(db, None, course.id, published.id)["title"] == "Torque"
    with pytest.raises(HTTPException) as refused:
        oversight.published_notes(db, None, course.id, draft.id)
    assert refused.value.status_code == 404


def test_a_course_outside_the_viewers_scope_is_not_found(db, course, monkeypatch):
    # A student is a member of the institution too, and oversees no course.
    monkeypatch.setattr(oversight, "_scoped_courses", lambda db, context: [])
    lecture = _lecture(db, course, "Torque", NoteStatus.APPROVED)
    for read in (lambda: oversight.course_teaching(db, None, course.id),
                 lambda: oversight.published_notes(db, None, course.id, lecture.id)):
        with pytest.raises(HTTPException) as refused:
            read()
        assert refused.value.status_code == 404


# ---- a lecture whose notes came back empty ------------------------------------------


def test_the_transcript_survives_unusable_notes_and_a_second_try(db, course, monkeypatch):
    from contextlib import nullcontext

    from app.models.transcript import Transcript
    from app.services import lecture_processing as processing

    lecture = Lecture(id=uuid4(), course_id=course.id, title="Torque",
                      source_type=LectureSourceType.AUDIO, source_path="a.webm",
                      status=LectureStatus.PROCESSING)
    db.add(lecture)
    db.commit()
    monkeypatch.setattr(processing, "file_for_processing",
                        lambda *args, **kwargs: nullcontext("a.webm"))
    for heard in ("mumble", "mumble, louder"):
        monkeypatch.setattr(processing, "process_lecture", lambda *args, **kwargs: {
            "transcript": heard, "notes": {"sections": []}, "debug_folder": "debug/x"})
        lecture.status = LectureStatus.PROCESSING
        db.commit()
        processing.process(db, lecture.id)
        db.expire_all()
        assert lecture.status == LectureStatus.FAILED
        assert lecture.processing_error == processing.AUDIO_UNUSABLE
        assert [row.content for row in db.query(Transcript)] == [heard]


def test_restarting_the_api_does_not_fail_a_lecture_a_worker_is_making(monkeypatch):
    from unittest.mock import Mock

    from app.services import lecture_processing as processing

    def lecture(updated_at):
        return SimpleNamespace(id=uuid4(), status=LectureStatus.PROCESSING,
                               processing_error=None, updated_at=updated_at)

    before = processing.STARTED_AT - timedelta(minutes=1)
    monkeypatch.setattr(processing.settings, "REDIS_URL", "redis://queue")
    assert processing.reclaim_if_orphaned(Mock(), lecture(before)) is False
    # A worker that died is still noticed, by how long nothing has happened.
    stuck = datetime.now(UTC) - processing.GIVE_UP_AFTER - timedelta(minutes=1)
    assert processing.reclaim_if_orphaned(Mock(), lecture(stuck)) is True
    monkeypatch.setattr(processing.settings, "REDIS_URL", "")
    assert processing.reclaim_if_orphaned(Mock(), lecture(before)) is True
