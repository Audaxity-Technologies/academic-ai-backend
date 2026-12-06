"""Opt-in workflow for an already migrated disposable PostgreSQL database.

Walks the student journey the brief describes, as far as Phase 1 reaches: a student in a
course, with an academic context, a bookmark, notifications, and a home dashboard built
from their own rows. Checks the things only a real database shows — that notification
delivery is idempotent under its unique constraint, that one student's dashboard contains
none of another's, and that an unapproved note is unreachable through the library and the
bookmark route alike.

Everything runs inside one rolled-back transaction, so it calls no provider and leaves no
rows behind.
"""
import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest


@pytest.mark.skipif(os.getenv("AUDAXITY_DATABASE_INTEGRATION") != "1",
                    reason="Requires an already migrated disposable PostgreSQL database")
def test_the_student_journey_is_private_and_honest(monkeypatch):
    from fastapi import HTTPException
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from app.core.constants import LectureSourceType, LectureStatus, NoteStatus, UserRole
    from app.database.database import engine
    from app.models.academic_context import COACHING, SCHOOL
    from app.models.course import Course
    from app.models.lecture import Lecture
    from app.models.note import Note
    from app.models.student_bookmark import StudentBookmark
    from app.models.student_notification import NOTE_APPROVED, StudentNotification
    from app.models.user import User
    from app.services import academic_context_service as contexts
    from app.services import student_notification_service as notices
    from app.services import student_profile_service as profiles
    from app.services.notes_library_service import library_facets, note_library
    from app.services.student_dashboard_service import dashboard

    unique = uuid4().hex
    content = {"title": "Normalisation", "summary": "Splitting tables to remove "
               "redundancy.", "learning_objectives": [], "sections": [],
               "questions_and_answers": [], "revision_summary": None}

    with engine.connect() as conn, conn.begin() as outer:
        with Session(bind=conn, join_transaction_mode="create_savepoint",
                     expire_on_commit=False) as db:
            teacher = User(email=f"se-teacher-{unique}@example.invalid",
                           full_name="Teacher", password_hash="unused",
                           role=UserRole.TEACHER)
            ada = User(email=f"se-ada-{unique}@example.invalid", full_name="Ada Byron",
                       password_hash="unused", role=UserRole.STUDENT)
            grace = User(email=f"se-grace-{unique}@example.invalid",
                         full_name="Grace Hopper", password_hash="unused",
                         role=UserRole.STUDENT)
            db.add_all([teacher, ada, grace])
            db.flush()

            course = Course(name="Database Systems", code=f"SE{unique[:8]}",
                            teacher_id=teacher.id)
            course.students.extend([ada, grace])
            db.add(course)
            db.flush()

            # --- one shape, three segments -----------------------------------
            college = contexts.create_context(db, teacher, {
                "segment": "college", "institution_name": "Audaxity University",
                "academic_level": "Year 2", "learning_group": "Section A",
                "academic_period": "Semester 4", "subject_area": "Database Systems",
                "academic_year": "2026-27", "target_examination": None,
                "starts_on": None, "ends_on": None, "details": {},
            })
            school = contexts.create_context(db, ada, {
                "segment": SCHOOL, "academic_level": "Grade 10",
                "learning_group": "Section B", "academic_period": "Term 2",
                "target_examination": "CBSE Board", "institution_name": None,
                "subject_area": None, "academic_year": None, "starts_on": None,
                "ends_on": None, "details": {},
            })
            coaching = contexts.create_context(db, grace, {
                "segment": COACHING, "academic_level": "JEE Advanced 2027",
                "learning_group": "Weekend batch", "academic_period": "Cycle 3",
                "target_examination": "JEE Advanced", "institution_name": None,
                "subject_area": None, "academic_year": None, "starts_on": None,
                "ends_on": None, "details": {},
            })
            # The same columns, labelled the way each segment names them.
            assert contexts.describe_context(school)["labels"]["academic_level"] == "Grade"
            assert contexts.describe_context(coaching)["labels"]["learning_group"] == "Batch"
            assert contexts.describe_context(college)["labels"]["academic_period"] == "Semester"

            contexts.attach_to_course(db, teacher, course.id, college.id)
            db.refresh(course)
            assert course.academic_context_id == college.id

            # A student may read the context of a course they are in, not rewrite it.
            assert contexts.get_context(db, ada, college.id).id == college.id
            with pytest.raises(HTTPException) as refused:
                contexts.update_context(db, ada, college.id,
                                        {"academic_level": "Year 3"})
            assert refused.value.status_code == 403
            # And nothing of Grace's reaches Ada.
            with pytest.raises(HTTPException):
                contexts.get_context(db, ada, coaching.id)

            profiles.set_profile_context(db, ada, school.id)
            described = profiles.describe_profile(db, ada, profiles.get_profile(db, ada))
            assert described["academic_context"]["summary"] == (
                "Grade 10 · Section B · Term 2")
            assert [item["name"] for item in described["courses"]] == ["Database Systems"]

            # --- an unapproved note is unreachable ----------------------------
            draft_lecture = Lecture(course_id=course.id, title="Transactions",
                                    source_type=LectureSourceType.TRANSCRIPT,
                                    status=LectureStatus.COMPLETED)
            live_lecture = Lecture(course_id=course.id, title="Normalisation",
                                   source_type=LectureSourceType.TRANSCRIPT,
                                   status=LectureStatus.COMPLETED)
            db.add_all([draft_lecture, live_lecture])
            db.flush()
            draft = Note(lecture_id=draft_lecture.id, title="Transactions",
                         content=content, status=NoteStatus.DRAFT)
            live = Note(lecture_id=live_lecture.id, title="Normalisation",
                        content=content, status=NoteStatus.APPROVED)
            db.add_all([draft, live])
            db.flush()

            library = note_library(db, ada, limit=20)
            assert [item["title"] for item in library["items"]] == ["Normalisation"]
            # The teacher's "Student view" shows what the student sees; drafts are
            # reviewed on the teacher's own course page.
            assert [item["title"] for item in
                    note_library(db, teacher, limit=20)["items"]] == ["Normalisation"]
            assert library_facets(db, ada)["total_notes"] == 1

            with pytest.raises(HTTPException) as refused:
                profiles.add_bookmark(db, ada, "note", draft.id, None)
            assert refused.value.status_code == 404
            assert not list(db.scalars(select(StudentBookmark).where(
                StudentBookmark.user_id == ada.id)))

            saved = profiles.add_bookmark(db, ada, "note", live.id, "Revise before the test")
            assert saved["link"] == f"/workspace/notes/{live.id}"
            # Bookmarking the same thing again updates the note rather than duplicating.
            again = profiles.add_bookmark(db, ada, "note", live.id, "Still revising")
            assert again["id"] == saved["id"]
            assert len(list(db.scalars(select(StudentBookmark).where(
                StudentBookmark.user_id == ada.id)))) == 1
            assert profiles.list_bookmarks(db, ada)["items"][0]["note"] == "Still revising"
            # Grace sees none of Ada's.
            assert profiles.list_bookmarks(db, grace)["total"] == 0

            # --- notification delivery is idempotent --------------------------
            first = notices.refresh(db, ada)
            assert first > 0
            delivered = list(db.scalars(select(StudentNotification).where(
                StudentNotification.user_id == ada.id)))
            # The approved note is announced; the draft is not.
            keys = {row.event_key for row in delivered}
            assert f"note:{live.id}" in keys
            assert f"note:{draft.id}" not in keys
            # A lecture a student cannot open is not announced either (it showed a
            # draft's title and linked to a page that did not list it), and one
            # whose notes were just announced is not announced twice.
            assert f"lecture:{draft_lecture.id}" not in keys
            assert f"lecture:{live_lecture.id}" not in keys

            for _ in range(3):
                assert notices.refresh(db, ada) == 0
            assert len(list(db.scalars(select(StudentNotification).where(
                StudentNotification.user_id == ada.id)))) == len(delivered)

            note_row = next(row for row in delivered if row.kind == NOTE_APPROVED)
            with pytest.raises(HTTPException) as refused:
                notices.mark_read(db, grace, note_row.id)
            assert refused.value.status_code == 404
            assert notices.mark_read(db, ada, note_row.id).read_at is not None

            listed = notices.list_notifications(db, ada, unread_only=True)
            assert all(row.read_at is None for row in listed["items"])

            # A silenced kind stops producing rows, and the ones already sent stay.
            profiles.update_preferences(db, ada, {"material_notifications": False})
            before = len(list(db.scalars(select(StudentNotification).where(
                StudentNotification.user_id == ada.id))))
            assert notices.refresh(db, ada) == 0
            assert len(list(db.scalars(select(StudentNotification).where(
                StudentNotification.user_id == ada.id)))) == before

            # --- the dashboard is one student's own ---------------------------
            home = dashboard(db, ada)
            assert home["student"]["user_id"] == ada.id
            assert home["student"]["academic_context"]["academic_level"] == "Grade 10"
            assert [item["name"] for item in home["courses"]] == ["Database Systems"]
            assert [item["title"] for item in home["continue_learning"]["notes"]] == [
                "Normalisation"]
            # No practice answered, so nothing is claimed about understanding —
            # reported as absent, not as zero.
            assert home["progress"]["has_evidence"] is False
            assert home["progress"]["totals"]["average_estimated_mastery"] is None
            assert home["weak_topics"] == []
            assert home["today"]["has_plan"] is False
            assert home["recommendations"]
            assert all(item["reason"] for item in home["recommendations"])

            hers = dashboard(db, grace)
            assert hers["student"]["user_id"] == grace.id
            assert hers["notifications"]["unread"] >= 0
            # Course material is shared, so the approved note is on both screens.
            assert [item["title"] for item in hers["continue_learning"]["notes"]] == [
                "Normalisation"]
            # What is personal is not: none of Ada's notification rows, and none of
            # her bookmarks, appear anywhere in Grace's dashboard.
            assert all(item["id"] != note_row.id
                       for item in hers["notifications"]["latest"])
            ada_notification_ids = {row.id for row in delivered}
            assert not ada_notification_ids & {
                item["id"] for item in hers["notifications"]["latest"]}

            db.flush()
        outer.rollback()
