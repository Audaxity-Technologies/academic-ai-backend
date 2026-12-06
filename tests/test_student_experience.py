"""One engine, three education segments, and nothing claimed without evidence."""
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.core.constants import NoteStatus, UserRole
from app.models.academic_context import (
    COACHING, COLLEGE, INDEPENDENT, SCHOOL, SEGMENT_LABELS, AcademicContext,
)
from app.models.student_bookmark import StudentBookmark
from app.models.student_notification import (
    KIND_PREFERENCES, LECTURE_ADDED, NOTE_APPROVED, NOTIFICATION_KINDS, REVISION_DUE,
    StudentNotification,
)
from app.models.student_profile import EXPLANATION_STYLES, StudentProfile
from app.models.topic_mastery import (
    INSUFFICIENT_EVIDENCE, LEARNING, NOT_ASSESSED, STRONG, TopicMastery,
)
from app.services import academic_context_service as contexts
from app.services import student_dashboard_service as dash
from app.services import student_links as links
from app.services import student_notification_service as notices
from app.services import student_profile_service as profiles

NOW = datetime(2026, 11, 12, 10, 0, tzinfo=UTC)
TODAY = NOW.date()


# --- The academic context abstraction --------------------------------------------------

def test_one_shape_describes_a_grade_a_batch_and_a_semester():
    school = AcademicContext(segment=SCHOOL, academic_level="Grade 10",
                             learning_group="Section B", academic_period="Term 2",
                             target_examination="CBSE Board", subject_area="Mathematics")
    coaching = AcademicContext(segment=COACHING, academic_level="JEE Advanced 2027",
                               learning_group="Weekend batch", academic_period="Cycle 3",
                               target_examination="JEE Advanced", subject_area="Physics")
    college = AcademicContext(segment=COLLEGE, academic_level="Year 2",
                              learning_group="Section A", academic_period="Semester 4",
                              subject_area="Database Systems")
    # Same columns, different words for them, so no screen hardcodes "Semester".
    assert school.labels()["academic_level"] == "Grade"
    assert coaching.labels()["learning_group"] == "Batch"
    assert college.labels()["academic_period"] == "Semester"
    assert school.describe() == "Grade 10 · Section B · Term 2"
    assert college.describe() == "Year 2 · Section A · Semester 4"


def test_a_context_with_nothing_filled_in_is_still_valid():
    bare = AcademicContext(segment=INDEPENDENT)
    assert bare.describe() == ""
    described = contexts.describe_context(bare)
    assert described["summary"] == ""
    assert described["academic_level"] is None
    assert described["labels"] == SEGMENT_LABELS[INDEPENDENT]
    # No context at all is also a valid answer, reported as absent.
    assert contexts.describe_context(None) is None


def test_every_segment_has_a_label_for_every_field():
    fields = {"academic_level", "learning_group", "academic_period", "subject_area",
              "target_examination"}
    for segment, labels in SEGMENT_LABELS.items():
        assert set(labels) == fields, segment


def test_an_unknown_segment_is_refused(monkeypatch):
    db = Mock()
    with pytest.raises(HTTPException) as refused:
        contexts.create_context(db, SimpleNamespace(id=uuid4()),
                                {"segment": "university"})
    assert refused.value.status_code == 422
    db.add.assert_not_called()


def test_only_whoever_created_a_context_may_change_it(monkeypatch):
    owner, other = uuid4(), uuid4()
    context = AcademicContext(id=uuid4(), owner_id=owner, segment=COLLEGE)
    db = Mock()
    db.get.return_value = context
    monkeypatch.setattr(contexts, "readable_context_ids", lambda *_: {context.id})
    # Readable is not writable: a student in the course can see it, not rewrite it.
    with pytest.raises(HTTPException) as refused:
        contexts.update_context(db, SimpleNamespace(id=other), context.id,
                                {"academic_level": "Year 3"})
    assert refused.value.status_code == 403
    contexts.update_context(db, SimpleNamespace(id=owner), context.id,
                            {"academic_level": "Year 3"})
    assert context.academic_level == "Year 3"


def test_a_context_outside_this_user_s_reach_is_not_found(monkeypatch):
    db = Mock()
    db.get.return_value = AcademicContext(id=uuid4(), segment=SCHOOL)
    monkeypatch.setattr(contexts, "readable_context_ids", lambda *_: set())
    with pytest.raises(HTTPException) as refused:
        contexts.get_context(db, SimpleNamespace(id=uuid4()), uuid4())
    assert refused.value.status_code == 404


# --- Preferences never decide access ---------------------------------------------------

def test_a_preference_is_never_an_access_decision():
    import inspect

    from app.services import notes_library_service as library

    # The note library decides what a student may read. If a preference ever appeared
    # in that decision, turning a toggle on could reveal a draft.
    source = inspect.getsource(library)
    for field in profiles.PREFERENCE_FIELDS:
        assert field not in source, field
    assert "NoteStatus.APPROVED" in source


def test_an_unsupported_explanation_style_is_refused(monkeypatch):
    monkeypatch.setattr(profiles, "get_profile",
                        lambda db, user: StudentProfile(user_id=user.id))
    with pytest.raises(HTTPException) as refused:
        profiles.update_preferences(Mock(), SimpleNamespace(id=uuid4()),
                                    {"explanation_style": "socratic"})
    assert refused.value.status_code == 422


def test_preferred_styles_match_what_the_tutor_accepts():
    from app.services.conversation_service import STYLES

    # A preference the tutor would ignore is a preference that silently does nothing.
    assert set(EXPLANATION_STYLES) == set(STYLES)


def test_only_known_preference_fields_are_written(monkeypatch):
    profile = StudentProfile(user_id=uuid4())
    monkeypatch.setattr(profiles, "get_profile", lambda db, user: profile)
    profiles.update_preferences(Mock(), SimpleNamespace(id=profile.user_id), {
        "larger_text": True, "role": UserRole.TEACHER, "user_id": uuid4(),
    })
    assert profile.larger_text is True
    # Nothing outside the preference list is assignable through this route.
    assert profile.user_id is not None
    assert not hasattr(profile, "role") or profile.role != UserRole.TEACHER


# --- Bookmarks are pointers, re-checked on every read ---------------------------------

def test_a_student_cannot_bookmark_an_unapproved_note(monkeypatch):
    note_id, lecture_id, course_id = uuid4(), uuid4(), uuid4()
    note = SimpleNamespace(id=note_id, lecture_id=lecture_id, title="Draft",
                           status=NoteStatus.DRAFT)
    db = Mock()
    db.scalar.return_value = note
    db.get.return_value = SimpleNamespace(id=lecture_id, course_id=course_id,
                                          title="Lecture")
    monkeypatch.setattr(profiles.CourseService, "get_course_for_user",
                        lambda self, cid, user: SimpleNamespace(id=cid))
    student = SimpleNamespace(id=uuid4(), role=UserRole.STUDENT)
    with pytest.raises(HTTPException) as refused:
        profiles.resolve_target(db, student, "note", note_id)
    assert refused.value.status_code == 404
    # The same note is readable by the teacher reviewing it.
    teacher = SimpleNamespace(id=uuid4(), role=UserRole.TEACHER)
    assert profiles.resolve_target(db, teacher, "note", note_id)["title"] == "Draft"


def test_a_bookmark_whose_material_went_away_is_not_listed(monkeypatch):
    user = SimpleNamespace(id=uuid4(), role=UserRole.STUDENT)
    kept, gone = uuid4(), uuid4()
    rows = [
        StudentBookmark(id=uuid4(), user_id=user.id, kind="note", target_id=kept),
        StudentBookmark(id=uuid4(), user_id=user.id, kind="note", target_id=gone),
    ]
    db = Mock()
    db.scalar.return_value = 2
    db.scalars.return_value = iter(rows)

    def resolve(_db, _user, kind, target_id):
        if target_id == gone:
            raise HTTPException(404, "Note not found")
        return {"course_id": uuid4(), "title": "Still here", "subtitle": None,
                "link": links.note(target_id)}

    monkeypatch.setattr(profiles, "resolve_target", resolve)
    result = profiles.list_bookmarks(db, user)
    assert [item["target_id"] for item in result["items"]] == [kept]
    # Counted, so the absence is visible rather than silent.
    assert result["unavailable"] == 1
    assert result["total"] == 2


def test_an_unknown_bookmark_kind_is_refused():
    with pytest.raises(HTTPException) as refused:
        profiles.add_bookmark(Mock(), SimpleNamespace(id=uuid4()), "syllabus", uuid4(),
                              None)
    assert refused.value.status_code == 422


# --- Notifications belong to one student ----------------------------------------------

def test_every_notification_kind_has_a_preference():
    assert set(KIND_PREFERENCES) == set(NOTIFICATION_KINDS)
    fields = set(profiles.PREFERENCE_FIELDS)
    for kind, preference in KIND_PREFERENCES.items():
        assert preference in fields, kind


def test_a_silenced_kind_produces_no_rows():
    quiet = StudentProfile(user_id=uuid4(), material_notifications=False,
                           revision_reminders=False, study_reminders=False,
                           result_notifications=True)
    allowed = notices.allowed_kinds(quiet)
    assert NOTE_APPROVED not in allowed
    assert LECTURE_ADDED not in allowed
    assert REVISION_DUE not in allowed
    assert "assessment_result" in allowed


def test_someone_else_s_notification_is_simply_not_found():
    db = Mock()
    db.scalar.return_value = None
    with pytest.raises(HTTPException) as refused:
        notices.mark_read(db, SimpleNamespace(id=uuid4()), uuid4())
    # Not 403: confirming it exists would already leak that it does.
    assert refused.value.status_code == 404


def test_delivery_cannot_tell_a_student_the_same_thing_twice():
    db = Mock()
    db.execute.return_value = SimpleNamespace(all=lambda: [(uuid4(),)])
    notices.deliver(db, uuid4(), [{
        "kind": NOTE_APPROVED, "event_key": "note:1", "course_id": uuid4(),
        "title": "Notes published", "body": None, "link": "/workspace/notes/1",
        "details": None,
    }])
    statement = str(db.execute.call_args.args[0]).casefold()
    assert "on conflict" in statement and "do nothing" in statement
    # Counted by what came back, not by a driver-dependent rowcount.
    assert "returning" in statement


def test_one_pass_cannot_bury_a_student():
    db = Mock()
    db.execute.return_value = SimpleNamespace(
        all=lambda: [(uuid4(),)] * notices.MAX_PER_PASS)
    rows = [{"kind": LECTURE_ADDED, "event_key": f"lecture:{index}",
             "course_id": None, "title": "New lecture", "body": None, "link": None,
             "details": None} for index in range(100)]
    notices.deliver(db, uuid4(), rows)
    sent = db.execute.call_args.args[0].compile().params
    assert sum(1 for key in sent if key.startswith("kind")) == notices.MAX_PER_PASS


def test_a_failed_refresh_never_breaks_the_page(monkeypatch):
    db = Mock()
    monkeypatch.setattr(notices, "get_profile",
                        lambda db, user: StudentProfile(user_id=user.id))
    monkeypatch.setattr(notices, "collect",
                        lambda *_: (_ for _ in ()).throw(RuntimeError("boom")))
    assert notices.refresh(db, SimpleNamespace(id=uuid4())) == 0
    db.rollback.assert_called_once()


# --- The dashboard reports absence as absence -----------------------------------------

def test_a_student_in_no_course_is_told_so_rather_than_shown_zeroes():
    assert dash.continue_learning(Mock(), SimpleNamespace(id=uuid4()), []) == {
        "notes": [], "practice": None, "has_history": False,
        # Nothing records which notes a student has opened, so the notes this
        # returns are the teacher's latest rather than anyone's reading history,
        # and the dashboard must not offer them as somewhere to pick back up.
        "notes_are_personal": False,
    }
    assert dash.today_plan(Mock(), SimpleNamespace(id=uuid4()), [], TODAY)["has_plan"] is False
    summary = dash.progress_summary(Mock(), SimpleNamespace(id=uuid4()), [], None, NOW)
    assert summary["has_evidence"] is False
    # Not 0.0: there is no measurement, which is a different statement.
    assert summary["totals"]["average_estimated_mastery"] is None
    assert dash.weak_topics(Mock(), SimpleNamespace(id=uuid4()), [], None, NOW) == []
    assert dash.upcoming(Mock(), SimpleNamespace(id=uuid4()), [], TODAY) == []


def test_recommendations_for_a_student_with_no_course_name_the_reason():
    items = dash.recommendations(Mock(), SimpleNamespace(id=uuid4()), [], None, NOW,
                                 TODAY)
    assert len(items) == 1
    assert items[0]["kind"] == "enrol"
    assert "enrolled" in items[0]["reason"]
    assert items[0]["link"] == links.courses()


def test_weak_topics_only_describe_topics_with_evidence(monkeypatch):
    from app.services.topic_mastery_service import MasteryThresholds

    user = SimpleNamespace(id=uuid4(), role=UserRole.STUDENT)
    course_id, weak_id, thin_id = uuid4(), uuid4(), uuid4()
    rows = [
        TopicMastery(user_id=user.id, course_id=course_id, topic_id=weak_id,
                     attempts=6, correct=2, incorrect=4, distinct_questions=5,
                     estimated_mastery=0.3, confidence=1.0, category=LEARNING,
                     demonstrated_mastery=0.4, interval_days=1,
                     last_attempt_at=NOW - timedelta(days=1)),
        TopicMastery(user_id=user.id, course_id=course_id, topic_id=thin_id,
                     attempts=1, correct=1, incorrect=0, distinct_questions=1,
                     estimated_mastery=1.0, confidence=0.2,
                     category=INSUFFICIENT_EVIDENCE, demonstrated_mastery=0.0,
                     interval_days=1, last_attempt_at=NOW),
    ]
    db = Mock()
    db.scalars.return_value = iter(rows)
    db.execute.return_value = SimpleNamespace(all=lambda: [
        (weak_id, "Joins"), (thin_id, "Indexing"), (course_id, "Databases"),
    ])
    found = dash.weak_topics(db, user, [course_id], MasteryThresholds(), NOW)
    titles = [item["title"] for item in found]
    assert "Joins" in titles
    # Every reason is a count already recorded, never a judgement about difficulty.
    joins = next(item for item in found if item["title"] == "Joins")
    assert "2 of 6 answers correct" in joins["reasons"][0]
    assert not any("difficult" in reason or "important" in reason
                   for reason in joins["reasons"])


def test_the_dashboard_never_treats_coverage_as_understanding():
    import inspect

    source = inspect.getsource(dash)
    # Mastery here comes only from topic_mastery rows, which hold graded answers.
    assert "TopicMastery" in source
    for forbidden in ("course_progress", "coverage_percentage", "SyllabusMapping"):
        assert forbidden not in source, forbidden


def test_a_planned_session_is_marked_as_the_student_s_own(monkeypatch):
    user = SimpleNamespace(id=uuid4(), role=UserRole.STUDENT)
    course_id, goal_id, session_id = uuid4(), uuid4(), uuid4()
    session = SimpleNamespace(id=session_id, title="Normalisation", minutes=30,
                              status="planned", topic_id=None)
    goal = SimpleNamespace(id=goal_id, title="Midterm", course_id=course_id)
    db = Mock()
    db.execute.return_value = SimpleNamespace(
        all=lambda: [(session, goal, SimpleNamespace(name="Databases"))])
    db.scalar.return_value = 0
    plan = dash.today_plan(db, user, [course_id], TODAY)
    assert plan["sessions"][0]["source"] == "plan"
    assert plan["planned_minutes"] == 30
    assert plan["completed_minutes"] == 0


# --- Links only point at pages that exist ---------------------------------------------

def test_every_link_the_api_hands_out_names_a_real_route():
    course_id, topic_id, note_id = uuid4(), uuid4(), uuid4()
    produced = [
        links.home(), links.courses(), links.course(course_id), links.note(note_id),
        links.topic(course_id, topic_id), links.practice(course_id, topic_id),
        links.flashcards(course_id), links.planner(course_id), links.progress(),
        links.notifications(), links.course_tab(course_id, "materials"),
    ]
    prefixes = {"/workspace", "/workspace/courses", "/workspace/notes",
                "/workspace/bookmarks", "/workspace/notifications",
                "/workspace/profile", "/workspace/progress"}
    for link in produced:
        path = link.split("?")[0].rstrip("/")
        # Either an exact route, or a course or note page with its identifier.
        assert (path in prefixes
                or path.startswith("/workspace/courses/")
                or path.startswith("/workspace/notes/")), link


def test_a_missing_course_falls_back_to_a_page_that_exists():
    assert links.course(None) == links.courses()
    assert links.practice(None) == links.courses()
    assert links.planner(None) == links.courses()
    assert links.topic(None, uuid4()) == links.courses()


def test_the_student_pages_show_a_teacher_only_approved_notes():
    # A teacher opens the student pages as "Student view": they must see what a
    # student sees. Drafts are reviewed on the teacher's own course page.
    from app.services.notes_library_service import visible_notes

    teacher = SimpleNamespace(id=uuid4(), role=UserRole.TEACHER)
    query = str(visible_notes(None, teacher))
    assert "notes.status = " in query
    assert "courses.teacher_id = " in query


def test_the_home_page_never_offers_a_teacher_a_draft():
    db = Mock()
    db.execute.return_value.all.return_value = []
    db.scalar.return_value = None
    teacher = SimpleNamespace(id=uuid4(), role=UserRole.TEACHER)
    dash.continue_learning(db, teacher, [uuid4()])
    query = str(db.execute.call_args_list[0].args[0])
    assert "notes.status = " in query
