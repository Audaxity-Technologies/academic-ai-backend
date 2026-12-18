"""Tests for the teaching planner: estimation, plan lifecycle, material, delivery.

The estimation tests are pure unit tests with stand-in objects, because the arithmetic
is the part that must be right whether or not a model is reachable. The rest run
against a real SQLite database through the real app, with the model call replaced, so
the routes, authorisation, migrations-equivalent metadata and service transactions are
all genuinely exercised. No test here contacts a provider or spends credits.
"""
import math
import uuid
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace as N

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.ai.planner import estimation as planner
from app.core.constants import LectureSourceType, LectureStatus, NoteStatus, UserRole
from app.database.base import Base
from app.database.dependencies.auth import get_current_user
from app.database.dependencies.database import get_db
from app.main import app
from app.models.course import Course
from app.models.lecture import Lecture
from app.models.note import Note
from app.models.syllabus import SyllabusTopic
from app.models.syllabus_document import SyllabusDocument
from app.models.syllabus_mapping import SyllabusMapping
from app.models.syllabus_unit import SyllabusUnit
from app.models.teaching_plan import MATERIAL_KINDS, PlannedClass, TeachingPlan
from app.models.transcript import Transcript
from app.models.user import User

TABLES = [
    "users", "courses", "course_students", "syllabus_documents", "syllabus_units",
    "syllabus_topics", "syllabus_subtopics", "teaching_plans", "planned_classes",
    "planned_class_topics", "class_materials", "lectures", "transcripts", "notes",
    "syllabus_mappings",
    # Class materials sit behind an institution feature switch, which reads these.
    "institutions", "institution_settings", "institution_memberships",
]


# --------------------------------------------------------------------------- #
# Estimation: the arithmetic, with no database and no model.
# --------------------------------------------------------------------------- #

def _unit(title, hours=None):
    return N(id=uuid.uuid4(), title=title, official_hours=hours)


def _topic(title, unit, parent=None, hours=None, number=None):
    return N(id=uuid.uuid4(), title=title, parent_id=parent,
             syllabus_unit_id=unit.id, number=number, official_hours=hours,
             description=None)


def test_official_topic_hours_are_used_and_estimates_are_labelled():
    unit = _unit("Unit I")
    stated = _topic("Normalisation", unit, hours=2.0)
    silent = _topic("Keys", unit)
    budgets = planner.build_budgets([stated, silent], {unit.id: unit})

    assert [item.minutes for item in budgets] == [120, planner.DEFAULT_TOPIC_MINUTES]
    assert [item.source for item in budgets] == ["official", "estimated"]


def test_unit_hours_are_shared_across_its_topics_by_weight():
    """A unit stating 9 hours must not give each of its topics 9 hours."""
    unit = _unit("Unit II", hours=9.0)
    plain = _topic("SQL basics", unit)
    rich = _topic("Joins", unit)
    children = [_topic("Inner join", unit, parent=rich.id),
                _topic("Outer join", unit, parent=rich.id)]

    budgets = planner.build_budgets([plain, rich, *children], {unit.id: unit})

    # 9 hours split by weight 1 (plain) against 3 (rich plus two subtopics).
    assert sum(item.minutes for item in budgets) == 540
    assert [item.minutes for item in budgets] == [135, 405]
    assert {item.source for item in budgets} == {"official"}


def test_subtopics_are_not_scheduled_as_their_own_classes():
    unit = _unit("Unit I")
    parent = _topic("Relational model", unit)
    budgets = planner.build_budgets(
        [parent, _topic("ER diagrams", unit, parent=parent.id)], {unit.id: unit}
    )
    assert [item.title for item in budgets] == ["Relational model"]
    assert budgets[0].subtopics == 1
    # The subtopic is paid for inside its parent rather than ignored.
    assert budgets[0].minutes == (
        planner.DEFAULT_TOPIC_MINUTES + planner.DEFAULT_SUBTOPIC_MINUTES
    )


def test_session_dates_skip_holidays_and_stop_at_the_end_of_term():
    dates = planner.session_dates(
        date(2027, 1, 4), date(2027, 1, 15), 3, {date(2027, 1, 6)}, 6
    )
    # Mon/Wed/Fri from 4 January, with Wednesday the 6th removed as a holiday.
    assert dates[:4] == [date(2027, 1, 4), date(2027, 1, 8), date(2027, 1, 11),
                         date(2027, 1, 13)]
    assert dates[4] == date(2027, 1, 15)
    # Nothing is invented past the end of term.
    assert dates[5] is None


def test_capacity_shortfall_is_reported_rather_than_hidden():
    unit = _unit("Unit I")
    topics = [_topic(f"Topic {index}", unit) for index in range(12)]
    course = N(id=uuid.uuid4(), name="Course", code="C1", semester=None,
               department=None, description=None, class_duration_minutes=60,
               classes_per_week=1, start_date=date(2027, 1, 4),
               end_date=date(2027, 1, 18))

    proposal = planner.propose_plan(course, topics, [unit], use_model=False)

    assert len(proposal.classes) > proposal.basis["calendar_capacity"]
    assert any("allow about" in line for line in proposal.assumptions)
    # The sessions that do not fit stay undated instead of running past the term.
    assert any(item.scheduled_on is None for item in proposal.classes)


def test_missing_hours_are_declared_as_estimates():
    unit = _unit("Unit I")
    course = N(id=uuid.uuid4(), name="Course", code="C1", semester=None,
               department=None, description=None, class_duration_minutes=60,
               classes_per_week=2, start_date=None, end_date=None)
    proposal = planner.propose_plan(course, [_topic("Only topic", unit)], [unit],
                                    use_model=False)
    assert any("every duration in this plan is an estimate" in line
               for line in proposal.assumptions)
    assert proposal.basis["estimated_hours_topics"] == 1
    assert proposal.basis["official_hours_topics"] == 0


def test_a_plan_that_drops_a_topic_is_refused(monkeypatch):
    """A model that silently leaves a topic unplanned must not be accepted."""
    unit = _unit("Unit I")
    budgets = planner.build_budgets(
        [_topic("A", unit), _topic("B", unit)], {unit.id: unit}
    )
    monkeypatch.setattr(planner.llm_client, "generate_content", lambda **_: {
        "classes": [{"title": "Only A", "kind": "lecture", "topics": [1],
                     "objectives": [], "teaching_notes": None}],
        "topics_needing_extra_time": [], "notes": [],
    })
    course = N(id=uuid.uuid4(), name="C", code="C", semester=None, department=None,
               description=None)
    with pytest.raises(planner.UnusablePlan, match="left unplanned"):
        planner.allocate_with_model(course, budgets, 2, 60, 1)


def test_a_plan_citing_a_topic_that_does_not_exist_is_refused(monkeypatch):
    unit = _unit("Unit I")
    budgets = planner.build_budgets([_topic("A", unit)], {unit.id: unit})
    monkeypatch.setattr(planner.llm_client, "generate_content", lambda **_: {
        "classes": [{"title": "Invented", "kind": "lecture", "topics": [1, 7],
                     "objectives": [], "teaching_notes": None}],
        "topics_needing_extra_time": [], "notes": [],
    })
    course = N(id=uuid.uuid4(), name="C", code="C", semester=None, department=None,
               description=None)
    with pytest.raises(planner.UnusablePlan, match="do not exist"):
        planner.allocate_with_model(course, budgets, 1, 60, 1)


def test_a_failing_model_still_produces_an_editable_plan(monkeypatch):
    """A provider outage must not leave the teacher with nothing."""
    unit = _unit("Unit I")
    topics = [_topic("A", unit), _topic("B", unit)]

    def explode(**_):
        raise RuntimeError("all providers failed")

    monkeypatch.setattr(planner.llm_client, "generate_content", explode)
    course = N(id=uuid.uuid4(), name="C", code="C", semester=None, department=None,
               description=None, class_duration_minutes=60, classes_per_week=2,
               start_date=date(2027, 2, 1), end_date=date(2027, 3, 1))

    proposal = planner.propose_plan(course, topics, [unit], use_model=True)

    assert proposal.classes
    assert proposal.basis["allocation"] == "deterministic"
    assert any("without a teaching model" in line for line in proposal.assumptions)
    # The teacher asked for the model, so the plan says it failed.
    assert any("could not be reached" in line for line in proposal.assumptions)

    # Choosing syllabus order on purpose is not reported as a failure.
    chosen = planner.propose_plan(course, topics, [unit], use_model=False)
    assert not any("could not be reached" in line for line in chosen.assumptions)


def test_syllabus_order_uses_the_printed_hours_without_wasting_class_time():
    """A 4-hour unit of 13 topics fits five 50-minute classes, not seven."""
    four_hours = _unit("Key-Value Databases", hours=4)
    five_hours = _unit("Introduction", hours=5)
    topics = ([_topic(f"Intro {index}", five_hours) for index in range(12)]
              + [_topic(f"KV {index}", four_hours) for index in range(13)])
    budgets = planner.build_budgets(topics, {four_hours.id: four_hours,
                                             five_hours.id: five_hours})

    draft = planner.allocate_deterministically(budgets, 50)
    lectures = [item for item in draft.classes if item.kind == "lecture"]

    assert len(lectures) == 6 + 5
    # Every topic is taught exactly once, in syllabus order, and no class mixes units.
    taught = [index for item in lectures for index in item.topics]
    assert taught == list(range(1, 26))
    for item in lectures:
        assert len({budgets[index - 1].unit_id for index in item.topics}) == 1
    # No class is planned for more than its length (allowing for rounding).
    for item in lectures:
        assert sum(budgets[index - 1].minutes for index in item.topics) <= 50 * 1.25


def test_the_lecture_classes_add_up_to_the_hours_the_syllabus_prints():
    """The defect a real syllabus exposed.

    BCSE204L prints 45 hours. The plan came back with 48 one-hour lecture
    classes — 2880 minutes against 2700 — while its own first assumption said
    every duration came from the printed hours. Each of the model's groups had
    been rounded on its own, and the roundings added up.
    """
    unit = _unit("Algorithms", hours=45)
    topics = [_topic(f"Topic {index}", unit) for index in range(22)]
    budgets = planner.build_budgets(topics, {unit.id: unit})
    # The model's own grouping: 22 topics in nine uneven sessions.
    groups = [[1, 2, 3], [4, 5], [6], [7, 8, 9, 10], [11, 12],
              [13, 14, 15], [16, 17], [18, 19, 20], [21, 22]]
    draft = planner.PlanDraft(classes=[
        planner.ClassDraft(title=f"Session {number}", kind="lecture", topics=group)
        for number, group in enumerate(groups, 1)])

    fitted, _ = planner.fit_to_hours(draft, budgets, 60)

    lectures = [item for item in fitted.classes if item.kind == "lecture"]
    # The whole property: the classes are the slots the budget needs, with no
    # rounding piled on top. (`build_budgets` rounds each topic's share, so the
    # budget itself is a few minutes over the printed 2700 — a separate and
    # much smaller drift than the one this test exists for.)
    needed = math.ceil(sum(item.minutes for item in budgets) / 60)
    assert len(lectures) == needed
    assert 45 <= needed <= 46


def test_every_group_the_model_made_still_gets_at_least_one_class():
    """More groups than the budget is a real overshoot, not one to hide.

    A group the model made is a group the teacher will teach, so it keeps its
    class and the plan says it needs more time than the syllabus prints.
    """
    unit = _unit("Short unit", hours=2)
    topics = [_topic(f"Topic {index}", unit) for index in range(6)]
    budgets = planner.build_budgets(topics, {unit.id: unit})
    draft = planner.PlanDraft(classes=[
        planner.ClassDraft(title=f"Session {index}", kind="lecture", topics=[index])
        for index in range(1, 7)])

    fitted, _ = planner.fit_to_hours(draft, budgets, 60)

    lectures = [item for item in fitted.classes if item.kind == "lecture"]
    assert len(lectures) == 6          # two printed hours, six groups
    assert {item.title for item in lectures} == {
        f"Session {index}" for index in range(1, 7)}


def test_a_model_plan_with_too_few_sessions_is_fitted_to_the_printed_hours():
    """The model grouped 45 hours into 26 sessions; the hours decide the count."""
    unit = _unit("Unit I", hours=4)
    guest = _unit("Guest lectures", hours=2)
    topics = [_topic(f"Topic {index}", unit) for index in range(8)] + [_topic("Guest", guest)]
    budgets = planner.build_budgets(topics, {unit.id: unit, guest.id: guest})
    draft = planner.PlanDraft(classes=[
        planner.ClassDraft(title="First half", kind="lecture", topics=[1, 2, 3, 4],
                           objectives=["Explain the first half"]),
        planner.ClassDraft(title="Second half", kind="lecture", topics=[5, 6, 7, 8]),
        planner.ClassDraft(title="Unit revision", kind="revision", topics=list(range(1, 9))),
        planner.ClassDraft(title="Industry talk", kind="lecture", topics=[9]),
    ])

    fitted, added = planner.fit_to_hours(draft, budgets, 50)
    titles = [item.title for item in fitted.classes]

    # Six classes of 50 minutes hold 300 minutes, and this syllabus prints 360.
    # Rounding each group on its own used to produce exactly that — a plan an
    # hour short of the syllabus while claiming its durations came from the
    # printed hours. The budget is now shared out across the groups by largest
    # remainder, so the classes are the smallest whole number of slots that
    # holds the printed minutes: ceil(360 / 50) = 8.
    assert titles == ["First half (part 1 of 3)", "First half (part 2 of 3)",
                      "First half (part 3 of 3)",
                      "Second half (part 1 of 3)", "Second half (part 2 of 3)",
                      "Second half (part 3 of 3)",
                      "Unit revision", "Industry talk (part 1 of 2)",
                      "Industry talk (part 2 of 2)"]
    assert added == 5
    assert len([item for item in fitted.classes if item.kind == "lecture"]) == 8
    # Every topic still lands in exactly one class of its own group, in order.
    assert [item.topics for item in fitted.classes[:6]] == [
        [1], [2, 3], [4], [5], [6, 7], [8]]
    # A topic longer than a class is taught in each of its classes.
    assert fitted.classes[-1].topics == [9] and fitted.classes[-2].topics == [9]
    # The model's objectives are kept on every part.
    assert fitted.classes[1].objectives == ["Explain the first half"]


def test_a_model_plan_that_already_fits_is_left_alone():
    unit = _unit("Unit I", hours=2)
    topics = [_topic(f"Topic {index}", unit) for index in range(4)]
    budgets = planner.build_budgets(topics, {unit.id: unit})
    draft = planner.PlanDraft(classes=[
        planner.ClassDraft(title="A", kind="lecture", topics=[1, 2]),
        planner.ClassDraft(title="B", kind="lecture", topics=[3, 4]),
    ])
    fitted, added = planner.fit_to_hours(draft, budgets, 60)
    assert added == 0 and [item.title for item in fitted.classes] == ["A", "B"]


def test_a_model_plan_ending_in_a_whole_course_revision_is_accepted(monkeypatch):
    """A final revision covering every topic used to fail validation (max 60 topics)."""
    unit = _unit("Unit I", hours=40)
    topics = [_topic(f"Topic {index}", unit) for index in range(96)]
    budgets = planner.build_budgets(topics, {unit.id: unit})
    lectures = [{"title": f"Class {start}", "kind": "lecture",
                 "topics": list(range(start, min(start + 2, 97))),
                 "objectives": [], "teaching_notes": None} for start in range(1, 97, 2)]
    monkeypatch.setattr(planner.llm_client, "generate_content", lambda **_: {
        "classes": lectures + [{"title": "Course revision", "kind": "revision",
                                "topics": list(range(1, 97)), "objectives": [],
                                "teaching_notes": None}],
        "topics_needing_extra_time": [], "notes": [],
    })
    course = N(id=uuid.uuid4(), name="C", code="C", semester=None, department=None,
               description=None)
    draft, _ = planner.allocate_with_model(course, budgets, 48, 50, 10)
    assert draft.classes[-1].kind == "revision"
    assert len(draft.classes[-1].topics) == 96


# --------------------------------------------------------------------------- #
# The real app against a real database.
# --------------------------------------------------------------------------- #

@pytest.fixture
def db_session(monkeypatch):
    engine = create_engine("sqlite:///:memory:",
                           connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    tables = [Base.metadata.tables[name] for name in TABLES]
    Base.metadata.create_all(engine, tables=tables)
    Session = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    # Background generation opens its own session, so it has to be pointed at this
    # database or it would write to the configured one.
    monkeypatch.setattr("app.database.session.SessionLocal", Session)
    session = Session()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(engine, tables=list(reversed(tables)))


@pytest.fixture
def world(db_session):
    """A teacher who owns a course with a confirmed four-topic syllabus."""
    teacher = User(id=uuid.uuid4(), email=f"t-{uuid.uuid4().hex}@example.com",
                   password_hash="x", full_name="Asha Rao", role=UserRole.TEACHER,
                   is_active=True)
    other = User(id=uuid.uuid4(), email=f"o-{uuid.uuid4().hex}@example.com",
                 password_hash="x", full_name="Other Teacher",
                 role=UserRole.TEACHER, is_active=True)
    student = User(id=uuid.uuid4(), email=f"s-{uuid.uuid4().hex}@example.com",
                   password_hash="x", full_name="Student", role=UserRole.STUDENT,
                   is_active=True)
    course = Course(id=uuid.uuid4(), name="Database Management Systems", code="CS301",
                    teacher_id=teacher.id, is_active=True, semester="Semester 3",
                    department="Computer Science", start_date=date(2027, 1, 4),
                    end_date=date(2027, 4, 30), classes_per_week=3,
                    class_duration_minutes=60)
    document = SyllabusDocument(id=uuid.uuid4(), course_id=course.id,
                                original_filename="syllabus.pdf", file_path="x.pdf",
                                file_type="pdf", version=1, is_active=True,
                                parsing_status="completed",
                                confirmed_at=datetime.now(UTC))
    unit = SyllabusUnit(id=uuid.uuid4(), syllabus_document_id=document.id,
                        unit_number=1, title="Unit I: Foundations", position=0)
    topics = [
        SyllabusTopic(id=uuid.uuid4(), course_id=course.id,
                      syllabus_document_id=document.id, syllabus_unit_id=unit.id,
                      title=title, position=index)
        for index, title in enumerate(
            ["Introduction to DBMS", "Database architecture", "Relational model",
             "Relational algebra"]
        )
    ]
    child = SyllabusTopic(id=uuid.uuid4(), course_id=course.id,
                          syllabus_document_id=document.id,
                          syllabus_unit_id=unit.id, title="ER diagrams",
                          position=4, parent_id=topics[2].id)
    db_session.add_all([teacher, other, student, course, document, unit, *topics, child])
    db_session.commit()
    return N(teacher=teacher, other=other, student=student, course=course,
             document=document, unit=unit, topics=topics, child=child)


@pytest.fixture
def client(db_session, world):
    def override_db():
        yield db_session

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = lambda: world.teacher
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def _stub_allocation(monkeypatch):
    """A well-formed model answer: four topics over three classes plus a revision."""
    monkeypatch.setattr(planner.llm_client, "generate_content", lambda **_: {
        "classes": [
            {"title": "What a database is", "kind": "lecture", "topics": [1],
             "objectives": ["Explain why databases exist"],
             "teaching_notes": "Open with a spreadsheet that has outgrown itself."},
            {"title": "Architecture and the relational model", "kind": "lecture",
             "topics": [2, 3], "objectives": ["Describe the three-level architecture"],
             "teaching_notes": None},
            {"title": "Relational algebra", "kind": "lecture", "topics": [4],
             "objectives": ["Apply selection and projection"], "teaching_notes": None},
            {"title": "Revision: Unit I", "kind": "revision", "topics": [1, 2, 3, 4],
             "objectives": ["Consolidate the unit"], "teaching_notes": None},
        ],
        "topics_needing_extra_time": [4],
        "notes": ["Relational algebra usually needs two sessions in practice."],
    })


def test_proposed_plan_is_a_draft_until_the_teacher_approves_it(client, monkeypatch,
                                                                world):
    _stub_allocation(monkeypatch)
    course_id = str(world.course.id)

    created = client.post(f"/api/v1/teaching/courses/{course_id}/plan/propose",
                          json={"holidays": ["2027-01-13"]})
    assert created.status_code == 201, created.text
    plan = created.json()

    assert plan["status"] == "draft"
    assert plan["source"] == "ai"
    assert plan["total_classes"] == 4
    assert plan["lecture_classes"] == 3
    assert [item["title"] for item in plan["classes"]][0] == "What a database is"
    # Topics are attached to the classes the model chose.
    assert [len(item["topics"]) for item in plan["classes"]] == [1, 2, 1, 4]
    # Dates follow the cadence and skip the holiday that was sent.
    assert [item["scheduled_on"] for item in plan["classes"]][:3] == [
        "2027-01-04", "2027-01-06", "2027-01-08"
    ]
    assert "2027-01-13" not in [item["scheduled_on"] for item in plan["classes"]]
    # The model's warning reaches the teacher rather than being swallowed, marked
    # as the model's: its own counts are not checked and have contradicted the
    # plan it produced.
    assert "Teaching model's note: Relational algebra usually needs two sessions "         "in practice." in plan["assumptions"]
    # What the system itself states is not attributed to the model.
    assert not any(line.startswith("Teaching model's note:") and "syllabus" in line
                   and "hours" in line for line in plan["assumptions"])

    approved = client.post(f"/api/v1/teaching/courses/{course_id}/plan/approve")
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"
    assert approved.json()["approved_at"] is not None


def test_a_course_without_a_timetable_is_told_what_is_missing(client, db_session,
                                                              world):
    world.course.classes_per_week = None
    db_session.commit()
    response = client.post(
        f"/api/v1/teaching/courses/{world.course.id}/plan/propose", json={}
    )
    assert response.status_code == 409
    assert "classes a week" in response.json()["detail"]


def test_planning_without_a_confirmed_syllabus_is_refused(client, db_session, world):
    world.document.is_active = False
    db_session.commit()
    response = client.post(
        f"/api/v1/teaching/courses/{world.course.id}/plan/propose", json={}
    )
    assert response.status_code == 409
    assert "Confirm a syllabus" in response.json()["detail"]


def test_reproposing_supersedes_the_draft_and_keeps_the_approved_plan(
    client, monkeypatch, db_session, world
):
    _stub_allocation(monkeypatch)
    course_id = str(world.course.id)
    first = client.post(f"/api/v1/teaching/courses/{course_id}/plan/propose", json={})
    client.post(f"/api/v1/teaching/courses/{course_id}/plan/approve")

    second = client.post(f"/api/v1/teaching/courses/{course_id}/plan/propose", json={})
    assert second.status_code == 201
    assert second.json()["version"] == 2
    assert second.json()["status"] == "draft"

    # The approved plan is still the one the course answers with.
    current = client.get(f"/api/v1/teaching/courses/{course_id}/plan").json()
    assert current["id"] == first.json()["id"]
    assert current["status"] == "approved"

    # Only ever one approved plan.
    approved = db_session.query(TeachingPlan).filter_by(
        course_id=world.course.id, status="approved"
    ).count()
    assert approved == 1


def test_the_teacher_can_edit_the_plan(client, monkeypatch, world):
    _stub_allocation(monkeypatch)
    course_id = str(world.course.id)
    plan = client.post(f"/api/v1/teaching/courses/{course_id}/plan/propose",
                       json={}).json()
    classes = plan["classes"]

    # Insert a class in the middle; the sequence stays contiguous.
    added = client.post(
        f"/api/v1/teaching/courses/{course_id}/plan/classes",
        json={"title": "Catch-up session", "kind": "buffer", "after_sequence": 1},
    )
    assert added.status_code == 201
    assert added.json()["sequence"] == 2
    after_insert = client.get(f"/api/v1/teaching/courses/{course_id}/plan").json()
    assert [item["sequence"] for item in after_insert["classes"]] == [1, 2, 3, 4, 5]
    assert after_insert["classes"][1]["title"] == "Catch-up session"

    # Change a date, a duration and the title.
    edited = client.patch(f"/api/v1/teaching/classes/{classes[0]['id']}", json={
        "title": "Why databases exist", "duration_minutes": 90,
        "scheduled_on": "2027-01-05",
    })
    assert edited.status_code == 200
    assert edited.json()["title"] == "Why databases exist"
    assert edited.json()["duration_minutes"] == 90
    assert edited.json()["scheduled_on"] == "2027-01-05"

    # Move a topic from class 3 to the new buffer class.
    moved = client.post(
        f"/api/v1/teaching/courses/{course_id}/plan/topics/move",
        json={"topic_id": str(world.topics[1].id),
              "from_class_id": classes[1]["id"], "to_class_id": added.json()["id"]},
    )
    assert moved.status_code == 204
    buffer_class = client.get(
        f"/api/v1/teaching/classes/{added.json()['id']}"
    ).json()["class"]
    assert [item["title"] for item in buffer_class["topics"]] == [
        "Database architecture"
    ]
    assert buffer_class["topics"][0]["source"] == "teacher"

    # Replace a class's topics outright.
    replaced = client.put(
        f"/api/v1/teaching/classes/{classes[2]['id']}/topics",
        json={"topic_ids": [str(world.topics[0].id), str(world.topics[3].id)]},
    )
    assert replaced.status_code == 200
    assert [item["title"] for item in replaced.json()["topics"]] == [
        "Introduction to DBMS", "Relational algebra"
    ]

    # Delete a class and the sequence closes up again.
    assert client.delete(
        f"/api/v1/teaching/classes/{added.json()['id']}"
    ).status_code == 204
    final = client.get(f"/api/v1/teaching/courses/{course_id}/plan").json()
    assert [item["sequence"] for item in final["classes"]] == [1, 2, 3, 4]


def test_a_topic_from_another_course_cannot_be_allocated(client, monkeypatch,
                                                         db_session, world):
    _stub_allocation(monkeypatch)
    plan = client.post(
        f"/api/v1/teaching/courses/{world.course.id}/plan/propose", json={}
    ).json()
    foreign = SyllabusTopic(id=uuid.uuid4(), course_id=uuid.uuid4(),
                            title="Someone else's topic", position=0)
    db_session.add(foreign)
    db_session.commit()

    response = client.put(
        f"/api/v1/teaching/classes/{plan['classes'][0]['id']}/topics",
        json={"topic_ids": [str(foreign.id)]},
    )
    assert response.status_code == 409
    assert "confirmed syllabus" in response.json()["detail"]


def test_rescheduling_leaves_held_classes_alone(client, monkeypatch, db_session,
                                                world):
    _stub_allocation(monkeypatch)
    course_id = str(world.course.id)
    plan = client.post(f"/api/v1/teaching/courses/{course_id}/plan/propose",
                       json={}).json()
    first = plan["classes"][0]
    client.patch(f"/api/v1/teaching/classes/{first['id']}",
                 json={"status": "completed"})

    response = client.post(f"/api/v1/teaching/courses/{course_id}/plan/reschedule",
                           json={"start_date": "2027-02-01", "holidays": []})
    assert response.status_code == 200
    classes = response.json()["classes"]
    # The class already held keeps its original date; the rest move.
    assert classes[0]["scheduled_on"] == "2027-01-04"
    assert classes[0]["status"] == "completed"
    assert classes[1]["scheduled_on"] == "2027-02-01"


def test_the_dashboard_says_what_is_waiting_on_the_teacher(client, monkeypatch,
                                                            db_session, world):
    overview = client.get("/api/v1/teaching/overview").json()
    assert overview["totals"]["courses"] == 1
    course = overview["courses"][0]
    assert course["syllabus"]["confirmed"] is True
    assert course["syllabus"]["topics"] == 5
    assert course["plan"]["status"] == "none"
    assert course["next_step"]["action"] == "propose_plan"
    # No lectures yet, so there is no coverage denominator to report against.
    assert course["coverage"]["coverage_percentage"] == 0.0

    _stub_allocation(monkeypatch)
    client.post(f"/api/v1/teaching/courses/{world.course.id}/plan/propose", json={})
    assert client.get("/api/v1/teaching/overview").json()[
        "courses"][0]["next_step"]["action"] == "approve_plan"

    client.post(f"/api/v1/teaching/courses/{world.course.id}/plan/approve")
    after = client.get("/api/v1/teaching/overview").json()["courses"][0]
    assert after["plan"]["status"] == "approved"
    assert after["plan"]["total_classes"] == 4
    assert after["next_class"]["sequence"] == 1
    assert after["next_step"]["action"] == "teach_next_class"


def test_schedule_progress_and_syllabus_coverage_are_reported_separately(
    client, monkeypatch, db_session, world
):
    """Holding a class is not evidence that its topics were taught."""
    _stub_allocation(monkeypatch)
    course_id = str(world.course.id)
    plan = client.post(f"/api/v1/teaching/courses/{course_id}/plan/propose",
                       json={}).json()
    client.post(f"/api/v1/teaching/courses/{course_id}/plan/approve")
    for item in plan["classes"][:2]:
        client.patch(f"/api/v1/teaching/classes/{item['id']}",
                     json={"status": "completed"})

    progress = client.get(f"/api/v1/teaching/courses/{course_id}/progress").json()

    assert progress["schedule"]["completed"] == 2
    assert progress["schedule"]["completion_percentage"] == 50.0
    # Two classes held, and still nothing evidenced as taught.
    assert progress["coverage"]["coverage_percentage"] == 0.0
    assert "different readings" in progress["note"]


def test_classes_past_their_date_are_counted_as_behind(client, monkeypatch,
                                                        db_session, world):
    _stub_allocation(monkeypatch)
    course_id = str(world.course.id)
    client.post(f"/api/v1/teaching/courses/{course_id}/plan/propose", json={})
    client.post(f"/api/v1/teaching/courses/{course_id}/plan/approve")
    # The fixture course runs in 2027; move it into the past.
    yesterday = date.today() - timedelta(days=1)
    for row in db_session.query(PlannedClass).all():
        row.scheduled_on = yesterday
    db_session.commit()

    progress = client.get(f"/api/v1/teaching/courses/{course_id}/progress").json()
    assert progress["schedule"]["behind_schedule"] == 4
    assert all(item["behind_schedule"] for item in progress["classes"])


# --------------------------------------------------------------------------- #
# Material generation.
# --------------------------------------------------------------------------- #

# A deck in the current plan format ("deck-2"), which is what the generator returns
# and what the service validates before retrieving images and rendering.
_SAY = "Start with a spreadsheet nobody can edit at once, then ask why."
DECK = {
    "format": "deck-2",
    "title": "What a database is",
    "subtitle": "Why files stop being enough",
    "slides": [
        {"id": 1, "stage": "open", "layout": "title", "heading": "What a database is",
         "minutes": 1, "speaker_notes": _SAY},
        {"id": 2, "stage": "open", "layout": "roadmap", "heading": "Two ideas fill the hour",
         "minutes": 2, "agenda": [{"label": "Why files fail", "minutes": 25},
                                  {"label": "What a DBMS adds", "minutes": 35}],
         "speaker_notes": _SAY},
        {"id": 3, "stage": "open", "layout": "objectives",
         "heading": "You will explain why databases exist", "minutes": 2,
         "points": ["Explain why databases exist", "Name three guarantees"],
         "speaker_notes": _SAY},
        {"id": 4, "stage": "define", "layout": "concept", "topic": 1, "minutes": 30,
         "heading": "Files duplicate data a database stores once",
         "definition": "A DBMS stores shared data once and controls access to it.",
         "points": ["Files duplicate data", "No concurrent writes"],
         "speaker_notes": "Draw two clerks editing one file."},
        {"id": 5, "stage": "summarise", "layout": "summary", "minutes": 20,
         "heading": "One copy, many users, rules enforced",
         "points": ["Why databases exist"], "speaker_notes": _SAY},
        {"id": 6, "stage": "close", "layout": "closing", "minutes": 5,
         "heading": "Next we see how tables hold the data",
         "points": ["List three files you share"], "next_up": "The relational model",
         "speaker_notes": _SAY},
    ],
}


def test_generating_a_deck_produces_a_downloadable_pptx(client, monkeypatch, world):
    _stub_allocation(monkeypatch)
    plan = client.post(
        f"/api/v1/teaching/courses/{world.course.id}/plan/propose", json={}
    ).json()
    class_id = plan["classes"][0]["id"]

    captured = {}

    def fake_generate(kind, course, planned_class, topics, unit_titles, total,
                      **neighbours):
        captured["kind"] = kind
        captured["topics"] = [topic.title for topic in topics]
        captured["duration"] = planned_class.duration_minutes
        return DECK, {"provider": "gemini", "model": "test-model",
                      "prompt_version": "materials-1", "usage": None}

    monkeypatch.setattr(
        "app.services.class_material_service.generate_material", fake_generate
    )

    queued = client.post(f"/api/v1/teaching/classes/{class_id}/materials/ppt")
    assert queued.status_code == 202
    assert queued.json()["status"] == "generating"

    # TestClient runs the background task before returning, so by now it is done.
    material = client.get(f"/api/v1/teaching/classes/{class_id}/materials/ppt").json()
    assert material["status"] == "ready", material
    assert material["has_file"] is True
    assert material["provider"] == "gemini"
    assert material["model"] == "test-model"
    assert material["content"]["title"] == "What a database is"

    # The generator was grounded in this class's own syllabus topics.
    assert captured["kind"] == "ppt"
    assert captured["topics"] == ["Introduction to DBMS"]
    assert captured["duration"] == 60

    download = client.get(f"/api/v1/teaching/materials/{material['id']}/download")
    assert download.status_code == 200
    assert download.headers["content-type"].startswith(
        "application/vnd.openxmlformats"
    )
    # A real zip-based Office file, not an empty response.
    assert download.content[:2] == b"PK"
    assert len(download.content) > 10_000


def test_subtopics_are_included_in_the_grounding_for_their_parent(client, monkeypatch,
                                                                   world):
    _stub_allocation(monkeypatch)
    plan = client.post(
        f"/api/v1/teaching/courses/{world.course.id}/plan/propose", json={}
    ).json()
    # Class 2 covers "Database architecture" and "Relational model", and the latter
    # has an "ER diagrams" subtopic.
    class_id = plan["classes"][1]["id"]
    seen = {}

    def fake_generate(kind, course, planned_class, topics, unit_titles, total,
                      **neighbours):
        seen["topics"] = [topic.title for topic in topics]
        seen["units"] = unit_titles
        return {"points": ["a"], "questions_to_ask": [], "bridge_to_today": "b"}, {}

    monkeypatch.setattr(
        "app.services.class_material_service.generate_material", fake_generate
    )
    client.post(f"/api/v1/teaching/classes/{class_id}/materials/recap")

    assert "ER diagrams" in seen["topics"]
    assert seen["units"] == ["Unit I: Foundations"]


def test_a_failed_generation_is_recorded_as_retryable(client, monkeypatch, world):
    _stub_allocation(monkeypatch)
    plan = client.post(
        f"/api/v1/teaching/courses/{world.course.id}/plan/propose", json={}
    ).json()
    class_id = plan["classes"][0]["id"]

    def explode(*_, **__):
        raise RuntimeError("provider down")

    monkeypatch.setattr(
        "app.services.class_material_service.generate_material", explode
    )
    client.post(f"/api/v1/teaching/classes/{class_id}/materials/notes")

    material = client.get(
        f"/api/v1/teaching/classes/{class_id}/materials/notes"
    ).json()
    assert material["status"] == "failed"
    assert "Try again" in material["error"]

    # Every provider out of quota is named as such, so the teacher knows to wait.
    from app.ai.llm.llm_client import PROVIDERS_UNAVAILABLE_MESSAGE, ProvidersUnavailable

    def unavailable(*_, **__):
        raise ProvidersUnavailable("All providers failed after 1 attempts each")

    monkeypatch.setattr(
        "app.services.class_material_service.generate_material", unavailable
    )
    client.post(f"/api/v1/teaching/classes/{class_id}/materials/notes")
    assert client.get(
        f"/api/v1/teaching/classes/{class_id}/materials/notes"
    ).json()["error"] == PROVIDERS_UNAVAILABLE_MESSAGE

    # Retrying replaces the failure rather than being blocked by it.
    monkeypatch.setattr(
        "app.services.class_material_service.generate_material",
        lambda *_, **__: ({"title": "T", "overview": "o", "sections": [
            {"heading": "h", "explanation": "e", "key_points": [], "board_work": None}
        ], "common_misconceptions": [], "closing_summary": "c"}, {}),
    )
    assert client.post(
        f"/api/v1/teaching/classes/{class_id}/materials/notes"
    ).status_code == 202
    assert client.get(
        f"/api/v1/teaching/classes/{class_id}/materials/notes"
    ).json()["status"] == "ready"


def test_material_that_does_not_match_its_schema_is_rejected(monkeypatch):
    """A deck with a layout the renderer cannot draw must not be stored."""
    from app.ai.materials import generation

    monkeypatch.setattr(generation.llm_client, "generate_content", lambda **_: {
        "title": "Bad deck", "slides": [
            {"layout": "interpretive-dance", "heading": "No", "bullets": []}
        ],
    })
    planned = N(sequence=1, title="Class", kind="lecture", duration_minutes=60,
                objectives=[])
    course = N(name="C", code="C1", semester=None, department=None)
    with pytest.raises(generation.UnusableMaterial, match="did not match"):
        generation.generate_material("ppt", course, planned, [], [], 1)


def test_the_class_workspace_lists_every_material_kind(client, monkeypatch, world):
    _stub_allocation(monkeypatch)
    plan = client.post(
        f"/api/v1/teaching/courses/{world.course.id}/plan/propose", json={}
    ).json()
    workspace = client.get(
        f"/api/v1/teaching/classes/{plan['classes'][1]['id']}"
    ).json()

    assert workspace["class"]["sequence"] == 2
    assert [item["title"] for item in workspace["class"]["topics"]] == [
        "Database architecture", "Relational model"
    ]
    assert [item["title"] for item in workspace["subtopics"]] == ["ER diagrams"]
    assert workspace["previous_class"]["sequence"] == 1
    assert workspace["next_class"]["sequence"] == 3
    assert "Relational algebra" in workspace["next_class"]["topics"]
    # Derived from MATERIAL_KINDS rather than listed here: this assertion was written
    # against seven kinds and silently became wrong the day an eighth was added, which
    # is exactly the breakage a hardcoded copy invites.
    kinds = {item["kind"]: item["status"] for item in workspace["materials"]}
    assert kinds == {kind: "absent" for kind in MATERIAL_KINDS}
    assert "teaching_pdf" in kinds


# --------------------------------------------------------------------------- #
# Planned against actually taught.
# --------------------------------------------------------------------------- #

def _recorded_lecture(db, world, planned_class_id, mappings):
    lecture = Lecture(id=uuid.uuid4(), course_id=world.course.id,
                      title="Recorded lecture", source_type=LectureSourceType.AUDIO,
                      status=LectureStatus.COMPLETED, alignment_status="completed",
                      planned_class_id=planned_class_id)
    db.add(lecture)
    db.add(Transcript(id=uuid.uuid4(), lecture_id=lecture.id,
                      content="A transcript of the lecture."))
    db.add(Note(id=uuid.uuid4(), lecture_id=lecture.id, title="Notes",
                content={"title": "Notes"}, status=NoteStatus.APPROVED))
    for topic, status in mappings:
        db.add(SyllabusMapping(
            id=uuid.uuid4(), lecture_id=lecture.id, syllabus_topic_id=topic.id,
            status=status, confidence=0.9, needs_review=False,
            evidence=[{"text": f"We covered {topic.title}.", "start_time": 10.0,
                       "end_time": 20.0, "transcript_offset": 0}],
        ))
    db.commit()
    return lecture


def test_delivery_separates_planned_missed_and_extra_topics(client, monkeypatch,
                                                             db_session, world):
    _stub_allocation(monkeypatch)
    plan = client.post(
        f"/api/v1/teaching/courses/{world.course.id}/plan/propose", json={}
    ).json()
    # Class 2 planned "Database architecture" and "Relational model".
    second = plan["classes"][1]
    _recorded_lecture(db_session, world, uuid.UUID(second["id"]), [
        (world.topics[1], "covered"),        # planned and taught
        (world.topics[3], "covered"),        # not planned for this class
        (world.topics[0], "mentioned"),      # only named in passing
    ])

    report = client.get(f"/api/v1/teaching/classes/{second['id']}/delivery").json()

    taught = {item["title"]: item["status"] for item in report["planned_topics"]}
    assert taught["Database architecture"] == "covered"
    # Planned but with no evidence at all.
    assert taught["Relational model"] == "not_covered"
    assert report["missed"] == ["Relational model"]
    assert [item["title"] for item in report["taught_additionally"]] == [
        "Relational algebra"
    ]
    # A topic merely mentioned is not credited as taught, and since it was not
    # planned for this class it is not listed as an extra either.
    assert "Introduction to DBMS" not in [
        item["title"] for item in report["taught_additionally"]
    ]
    assert report["planned_topics"][0]["evidence"][0]["start_time"] == 10.0
    assert "no evidence in the recording" in report["message"]


def test_a_subtopic_counts_towards_the_parent_topic_that_was_planned(
    client, monkeypatch, db_session, world
):
    _stub_allocation(monkeypatch)
    plan = client.post(
        f"/api/v1/teaching/courses/{world.course.id}/plan/propose", json={}
    ).json()
    second = plan["classes"][1]
    # Only the subtopic "ER diagrams" is evidenced, not its parent directly.
    _recorded_lecture(db_session, world, uuid.UUID(second["id"]),
                      [(world.child, "covered")])

    report = client.get(f"/api/v1/teaching/classes/{second['id']}/delivery").json()
    relational = next(item for item in report["planned_topics"]
                      if item["title"] == "Relational model")
    assert relational["status"] == "covered"
    assert relational["evidenced_by"] == "ER diagrams"
    assert "Relational model" not in report["missed"]


def test_a_class_marked_held_with_no_recording_says_so(client, monkeypatch, world):
    _stub_allocation(monkeypatch)
    plan = client.post(
        f"/api/v1/teaching/courses/{world.course.id}/plan/propose", json={}
    ).json()
    first = plan["classes"][0]
    client.patch(f"/api/v1/teaching/classes/{first['id']}",
                 json={"status": "completed"})

    report = client.get(f"/api/v1/teaching/classes/{first['id']}/delivery").json()
    assert report["marked_held"] is True
    assert report["missed"] == ["Introduction to DBMS"]
    assert "no lecture recording is linked" in report["message"]


def test_a_lecture_can_be_linked_to_a_class_afterwards(client, monkeypatch,
                                                        db_session, world):
    _stub_allocation(monkeypatch)
    plan = client.post(
        f"/api/v1/teaching/courses/{world.course.id}/plan/propose", json={}
    ).json()
    lecture = _recorded_lecture(db_session, world, None,
                               [(world.topics[0], "covered")])
    first = plan["classes"][0]

    linked = client.post(
        f"/api/v1/teaching/lectures/{lecture.id}/planned-class",
        json={"planned_class_id": first["id"]},
    )
    assert linked.status_code == 200
    report = client.get(f"/api/v1/teaching/classes/{first['id']}/delivery").json()
    assert report["missed"] == []
    assert report["coverage_percentage"] == 100.0

    # And detached again.
    assert client.post(
        f"/api/v1/teaching/lectures/{lecture.id}/planned-class",
        json={"planned_class_id": None},
    ).json()["planned_class_id"] is None


def test_a_lecture_cannot_be_linked_to_another_courses_class(client, monkeypatch,
                                                              db_session, world):
    _stub_allocation(monkeypatch)
    plan = client.post(
        f"/api/v1/teaching/courses/{world.course.id}/plan/propose", json={}
    ).json()
    foreign_course = Course(id=uuid.uuid4(), name="Other", code="OT1",
                            teacher_id=world.teacher.id, is_active=True)
    db_session.add(foreign_course)
    db_session.commit()
    lecture = Lecture(id=uuid.uuid4(), course_id=foreign_course.id, title="Elsewhere",
                      source_type=LectureSourceType.AUDIO,
                      status=LectureStatus.COMPLETED)
    db_session.add(lecture)
    db_session.commit()

    response = client.post(
        f"/api/v1/teaching/lectures/{lecture.id}/planned-class",
        json={"planned_class_id": plan["classes"][0]["id"]},
    )
    assert response.status_code == 409
    assert "different course" in response.json()["detail"]


# --------------------------------------------------------------------------- #
# Authorisation.
# --------------------------------------------------------------------------- #

def test_a_student_cannot_use_the_planner(client, world):
    app.dependency_overrides[get_current_user] = lambda: world.student
    for method, path in [
        ("get", "/api/v1/teaching/overview"),
        ("get", f"/api/v1/teaching/courses/{world.course.id}/progress"),
        ("post", f"/api/v1/teaching/courses/{world.course.id}/plan/propose"),
    ]:
        response = getattr(client, method)(
            path, **({"json": {}} if method == "post" else {})
        )
        assert response.status_code == 403, path
        assert "Only teachers" in response.json()["detail"]


def test_another_teacher_cannot_read_or_plan_this_course(client, monkeypatch, world):
    _stub_allocation(monkeypatch)
    plan = client.post(
        f"/api/v1/teaching/courses/{world.course.id}/plan/propose", json={}
    ).json()
    class_id = plan["classes"][0]["id"]

    app.dependency_overrides[get_current_user] = lambda: world.other
    assert client.get(
        f"/api/v1/teaching/courses/{world.course.id}/plan"
    ).status_code == 403
    assert client.get(f"/api/v1/teaching/classes/{class_id}").status_code == 403
    assert client.post(
        f"/api/v1/teaching/classes/{class_id}/materials/ppt"
    ).status_code == 403
    assert client.get(
        f"/api/v1/teaching/classes/{class_id}/delivery"
    ).status_code == 403
    # Their own dashboard simply has nothing in it.
    assert client.get("/api/v1/teaching/overview").json()["courses"] == []


def test_the_plan_editor_offers_the_topics_of_the_plans_own_syllabus(
    client, monkeypatch, db_session, world
):
    # A teacher confirms a newer syllabus after approving a plan. The plan's
    # classes still hold the first version's topics and may only hold those, so
    # the editor must offer that version, and say a newer one is confirmed.
    _stub_allocation(monkeypatch)
    course_id = str(world.course.id)
    plan = client.post(f"/api/v1/teaching/courses/{course_id}/plan/propose",
                       json={}).json()
    client.post(f"/api/v1/teaching/courses/{course_id}/plan/approve")

    world.document.is_active = False
    db_session.flush()  # one active version per course
    newer = SyllabusDocument(id=uuid.uuid4(), course_id=world.course.id,
                             original_filename="syllabus-v2.pdf", file_path="y.pdf",
                             file_type="pdf", version=2, is_active=True,
                             parsing_status="completed",
                             confirmed_at=datetime.now(UTC))
    db_session.add(newer)
    db_session.flush()
    db_session.add(SyllabusTopic(id=uuid.uuid4(), course_id=world.course.id,
                                 syllabus_document_id=newer.id,
                                 title="Introduction to DBMS (revised)", position=0))
    db_session.commit()

    editor = client.get(f"/api/v1/teaching/courses/{course_id}/plannable-topics")
    assert editor.status_code == 200
    body = editor.json()
    assert body["syllabus_document_id"] == str(world.document.id)
    assert body["active_syllabus_document_id"] == str(newer.id)
    offered = {topic["id"] for topic in body["topics"]}
    allocated = {topic["syllabus_topic_id"]
                 for planned in plan["classes"] for topic in planned["topics"]}
    assert allocated <= offered

    # A topic the editor offers can be saved.
    first_class = plan["classes"][0]
    keep = [topic["syllabus_topic_id"] for topic in first_class["topics"]]
    extra = next(topic["id"] for topic in body["topics"] if topic["id"] not in keep)
    saved = client.put(f"/api/v1/teaching/classes/{first_class['id']}/topics",
                       json={"topic_ids": [*keep, extra]})
    assert saved.status_code == 200


def test_without_a_plan_the_editor_offers_the_confirmed_syllabus(client, world):
    body = client.get(
        f"/api/v1/teaching/courses/{world.course.id}/plannable-topics"
    ).json()
    assert body["syllabus_document_id"] == str(world.document.id)
    assert body["active_syllabus_document_id"] == str(world.document.id)


def _newer_syllabus(db, world):
    """A second confirmed version with the same topic titles, now the active one."""
    world.document.is_active = False
    db.flush()  # one active version per course
    newer = SyllabusDocument(id=uuid.uuid4(), course_id=world.course.id,
                             original_filename="syllabus-v2.pdf", file_path="y.pdf",
                             file_type="pdf", version=2, is_active=True,
                             parsing_status="completed",
                             confirmed_at=datetime.now(UTC))
    db.add(newer)
    db.flush()
    topics = [SyllabusTopic(id=uuid.uuid4(), course_id=world.course.id,
                            syllabus_document_id=newer.id, title=topic.title,
                            position=topic.position)
              for topic in world.topics]
    db.add_all(topics)
    db.commit()
    return topics


def test_delivery_ignores_evidence_from_another_syllabus_version(
    client, monkeypatch, db_session, world
):
    # The lecture was aligned to both versions. Only the plan's version is
    # compared; the other version's copy of a planned topic is not an "extra".
    _stub_allocation(monkeypatch)
    plan = client.post(
        f"/api/v1/teaching/courses/{world.course.id}/plan/propose", json={}
    ).json()
    newer = _newer_syllabus(db_session, world)
    second = plan["classes"][1]
    _recorded_lecture(db_session, world, uuid.UUID(second["id"]), [
        (world.topics[1], "covered"),
        (world.topics[2], "covered"),
        (newer[1], "covered"),
        (newer[2], "covered"),
    ])

    report = client.get(f"/api/v1/teaching/classes/{second['id']}/delivery").json()

    assert report["comparable"] is True
    assert report["missed"] == []
    assert report["taught_additionally"] == []


def test_a_lecture_checked_against_another_version_is_not_reported_as_missed(
    client, monkeypatch, db_session, world
):
    # Aligned only to a newer syllabus: nothing can be said about the plan's
    # topics, so none is listed as missed and nothing as taught beyond the plan.
    _stub_allocation(monkeypatch)
    plan = client.post(
        f"/api/v1/teaching/courses/{world.course.id}/plan/propose", json={}
    ).json()
    newer = _newer_syllabus(db_session, world)
    second = plan["classes"][1]
    _recorded_lecture(db_session, world, uuid.UUID(second["id"]), [
        (newer[1], "covered"),
        (newer[2], "covered"),
    ])

    report = client.get(f"/api/v1/teaching/classes/{second['id']}/delivery").json()

    assert report["comparable"] is False
    assert report["missed"] == []
    assert report["taught_additionally"] == []
    assert "different version of the syllabus" in report["message"]
