"""Give the demo college a course that is three weeks into its term.

Why this exists. The demo college had one course with nothing recorded, so the teacher,
student and administration pages all showed an empty beginning. This adds the ordinary
middle of a term: Design and Analysis of Algorithms, taught by a second teacher, with a
confirmed syllabus, an approved plan of 30 classes, nine classes recorded and their
notes written. The last note is left waiting for approval, because that is the state a
teacher most often opens the app to, and approving it is worth showing.

**All of it is sample data.** The teaching in `demo_daa_content` was written by hand;
nobody recorded these classes, and the practice answers are invented. Never run this
where real students are enrolled. Answers are marked by the app's own grader and
mastery is worked out from them by its own engine.

Dates are counted back from the day it is first run. If the course already exists
nothing is changed, so run it close to a demonstration.

Run `scripts.seed_demo` first, then:

    python -m scripts.seed_daa_demo
"""
import sys
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from uuid import uuid5

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.core.constants import (  # noqa: E402
    LectureSourceType, LectureStatus, NoteStatus, UserRole,
)
from app.database.database import engine  # noqa: E402
from app.models.academic_structure import AcademicGroup  # noqa: E402
from app.models.course import Course  # noqa: E402
from app.models.institution import ROLE_MEMBER, Institution  # noqa: E402
from app.models.lecture import Lecture  # noqa: E402
from app.models.note import Note  # noqa: E402
from app.models.practice_exam import PracticeExam  # noqa: E402
from app.models.syllabus import SyllabusTopic  # noqa: E402
from app.models.syllabus_document import SyllabusDocument  # noqa: E402
from app.models.syllabus_mapping import SyllabusMapping  # noqa: E402
from app.models.syllabus_unit import SyllabusUnit  # noqa: E402
from app.models.teaching_plan import (  # noqa: E402
    CLASS_COMPLETED, CLASS_PLANNED, KIND_ASSESSMENT, KIND_LECTURE, KIND_REVISION,
    PLAN_APPROVED, PlannedClass, PlannedClassTopic, TeachingPlan,
)
from app.models.transcript import Transcript  # noqa: E402
from app.models.user import User  # noqa: E402
from app.schemas.note import NoteContent  # noqa: E402
from app.schemas.practice_exam import ExamAnswer  # noqa: E402
from app.services.practice_exam_service import grade  # noqa: E402
from app.services.question_mapping_service import sync_exam_mappings  # noqa: E402
from app.services.topic_mastery_service import recompute_course_mastery  # noqa: E402
from demo_daa_content import ANSWERS, CLASSES, QUESTIONS, SYLLABUS  # noqa: E402
from seed_demo import ensure_membership, ensure_user  # noqa: E402
from seed_student_progress_demo import NAMESPACE, stored_question  # noqa: E402
from seed_teaching_demo import _embed  # noqa: E402

COURSE_CODE = "DEMO-COL-DAA"
TEACHER = ("kavya@demo-college.example", "Kavya Iyer (Demo)")
MINUTES = 60
TEACHING_DAYS = (0, 2, 4)  # Monday, Wednesday, Friday
HOLIDAYS = {(1, 1), (1, 26), (8, 15), (10, 2), (12, 25)}  # fixed dates, as (month, day)
# A revision class follows these units, so nine taught topics are ten classes held.
REVISE_AFTER = (1, 3, 5)
HELD = len(CLASSES) + 1


def is_class_day(day: date) -> bool:
    return day.weekday() in TEACHING_DAYS and (day.month, day.day) not in HOLIDAYS


def teaching_days(today: date, count: int) -> list[date]:
    """`count` class days, of which the first HELD are before today."""
    first, held = today, 0
    while held < HELD:
        first -= timedelta(days=1)
        held += is_class_day(first)
    days, cursor = [], first
    while len(days) < count:
        if is_class_day(cursor):
            days.append(cursor)
        cursor += timedelta(days=1)
    return days


def at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute), tzinfo=UTC)


def add_syllabus(db: Session, course: Course, confirmed: datetime):
    hierarchy = {
        "subject_name": course.name, "course_code": COURSE_CODE, "references": [],
        "learning_outcomes": ["Analyse the running time of an algorithm",
                              "Choose a design technique and justify it"],
        "assessment": [], "needs_review": False, "review_reason": None,
        "units": [{
            "title": title, "number": str(number), "description": None, "pages": [],
            "hours": float(sum(sessions for _, _, sessions in topics)),
            "topics": [{"title": name, "number": f"{number}.{index}",
                        "description": about, "pages": [], "hours": None,
                        "subtopics": []}
                       for index, (name, about, _) in enumerate(topics, 1)],
        } for number, (title, topics) in enumerate(SYLLABUS, 1)],
    }
    document = SyllabusDocument(
        course_id=course.id, original_filename="demo_daa_syllabus.pdf",
        file_path="uploads/syllabi/demo-daa-seeded.pdf", file_type="pdf", version=1,
        is_active=True, parsing_status="completed", confirmed_at=confirmed,
        hierarchy=hierarchy,
        parsing_report={"pages_processed": 2, "units": len(SYLLABUS),
                        "topics": sum(len(topics) for _, topics in SYLLABUS),
                        "subtopics": 0, "empty_pages": [], "ocr_pages": [],
                        "warnings": ["Seeded demonstration syllabus."],
                        "needs_review": False})
    db.add(document)
    db.flush()
    topics: dict[str, SyllabusTopic] = {}
    inputs = []
    for position, unit_node in enumerate(hierarchy["units"]):
        unit = SyllabusUnit(
            syllabus_document_id=document.id, unit_number=position + 1,
            title=unit_node["title"], number=unit_node["number"], position=position,
            pages=[], official_hours=unit_node["hours"])
        db.add(unit)
        db.flush()
        for node in unit_node["topics"]:
            topics[node["title"]] = SyllabusTopic(
                course_id=course.id, syllabus_document_id=document.id,
                syllabus_unit_id=unit.id, title=node["title"], number=node["number"],
                description=node["description"], pages=[], position=len(topics))
            inputs.append(f"{unit_node['title']} > {node['title']}")
    vectors = _embed(inputs)
    for topic, vector in zip(topics.values(), vectors or (), strict=False):
        topic.embedding = vector
    db.add_all(topics.values())
    db.flush()
    return document, topics


def planned_sessions() -> list[tuple[str, str, list[str]]]:
    """Every class of the plan, as (kind, title, topics)."""
    sessions = []
    for index, (unit, topics) in enumerate(SYLLABUS):
        for name, _, count in topics:
            for part in range(1, count + 1):
                suffix = f" ({part} of {count})" if count > 1 else ""
                sessions.append((KIND_LECTURE, name + suffix, [name]))
        if index in REVISE_AFTER:
            covered = SYLLABUS[index - 1:index + 1]
            sessions.append((
                KIND_REVISION, f"Revision: units {index} and {index + 1}",
                [name for _, rows in covered for name, _, _ in rows]))
    sessions.append((KIND_ASSESSMENT, "Final assessment", []))
    return sessions


def add_plan(db: Session, course: Course, document, topics, days,
             approved: datetime) -> list[PlannedClass]:
    plan = TeachingPlan(
        course_id=course.id, syllabus_document_id=document.id, version=1,
        status=PLAN_APPROVED, source="deterministic", approved_at=approved,
        approved_by=course.teacher_id,
        assumptions=["Sample plan for demonstrations. Unit hours come from the syllabus; "
                     "the grouping was written by hand."],
        basis={"prompt_version": "seed", "allocation": "seeded", "seeded": True,
               "official_hours_topics": 0, "estimated_hours_topics": len(topics),
               "total_topics": len(topics), "slot_minutes": MINUTES,
               "classes_per_week": course.classes_per_week})
    db.add(plan)
    db.flush()
    classes = []
    for sequence, ((kind, title, names), day) in enumerate(
            zip(planned_sessions(), days, strict=True), 1):
        done = sequence <= HELD
        planned = PlannedClass(
            teaching_plan_id=plan.id, sequence=sequence, title=title, kind=kind,
            status=CLASS_COMPLETED if done else CLASS_PLANNED, scheduled_on=day,
            completed_at=at(day, 6) if done else None, duration_minutes=MINUTES,
            objectives=(note_for(names[0])["learning_objectives"]
                        if kind == KIND_LECTURE and note_for(names[0])
                        else [f"Review: {name}" for name in names]
                        or ["Show what has been learned across the course"]))
        db.add(planned)
        db.flush()
        for position, name in enumerate(names):
            db.add(PlannedClassTopic(
                planned_class_id=planned.id, syllabus_topic_id=topics[name].id,
                position=position, source="deterministic",
                allocated_minutes=MINUTES if kind == KIND_LECTURE else None))
        classes.append(planned)
    return classes


def note_for(topic: str) -> dict | None:
    return next((item["note"] for item in CLASSES if item["topic"] == topic), None)


def add_lectures(db: Session, course: Course, classes, topics) -> None:
    held = [item for item in classes[:HELD] if item.kind == KIND_LECTURE]
    for index, (content, planned) in enumerate(zip(CLASSES, held, strict=True)):
        # Held to the schema a generated note is held to.
        NoteContent.model_validate(content["note"])
        taught = at(planned.scheduled_on, 6)
        approved = index < len(CLASSES) - 1
        lecture = Lecture(
            course_id=course.id, title=content["topic"], planned_class_id=planned.id,
            source_type=LectureSourceType.TRANSCRIPT, status=LectureStatus.COMPLETED,
            alignment_status="completed", created_at=taught, updated_at=taught)
        db.add(lecture)
        db.flush()
        db.add(Transcript(lecture_id=lecture.id, content=content["transcript"]))
        written = taught + timedelta(hours=3 if approved else 1)
        db.add(Note(lecture_id=lecture.id, title=content["note"]["title"],
                    content=content["note"], created_at=written, updated_at=written,
                    status=NoteStatus.APPROVED if approved else NoteStatus.DRAFT))
        for name, topic in topics.items():
            covered = name == content["topic"]
            quote = content["evidence"]
            db.add(SyllabusMapping(
                lecture_id=lecture.id, syllabus_topic_id=topic.id,
                status="covered" if covered else "not_covered",
                confidence=0.97 if covered else 0.0, needs_review=False,
                evidence=[{"text": quote, "start_time": None, "end_time": None,
                           "transcript_offset": content["transcript"].index(quote)}]
                if covered else []))
    db.flush()


def add_practice(db: Session, course: Course, document, topics, now: datetime) -> None:
    for offset, (name, marks) in enumerate(ANSWERS.items()):
        student = db.scalar(select(User).where(
            User.email == f"{name}@demo-college.example"))
        # Units 1 and 2 about a week ago, then unit 3. Nobody is examined on a topic
        # before the class that taught it.
        rows = list(zip(QUESTIONS.items(), marks, strict=True))
        for sitting, (part, days_ago) in enumerate(((rows[:6], 6), (rows[6:], 0))):
            questions, answers = [], []
            for (title, entries), right_wrong in part:
                for entry, mark in zip(entries, right_wrong, strict=True):
                    question = stored_question(topics[title].id, entry)
                    right = question["correct_index"]
                    questions.append(question)
                    answers.append(ExamAnswer(
                        choice=right if mark == "1" else (right + 1) % 4,
                        seconds=40 + 6 * offset))
            began = now - timedelta(days=days_ago, hours=offset + 1)
            exam = PracticeExam(
                id=uuid5(NAMESPACE, f"daa:{student.email}:{sitting}"),
                user_id=student.id, course_id=course.id, difficulty="medium",
                duration_minutes=None, questions=questions, created_at=began)
            exam.result = grade(exam, answers, began + timedelta(minutes=14)
                                ).model_dump(mode="json")
            db.add(exam)
            db.flush()
            sync_exam_mappings(db, exam)
        recompute_course_mastery(db, student.id, course.id, document.id, commit=False)


def seed(db: Session, now: datetime | None = None) -> bool:
    now = now or datetime.now(UTC)
    if db.scalar(select(Course).where(Course.code == COURSE_CODE)):
        print(f"  {COURSE_CODE} already exists; nothing was changed")
        return False
    institution = db.scalar(select(Institution).where(
        Institution.slug == "demo-state-college"))
    group = db.scalar(select(AcademicGroup).where(
        AcademicGroup.institution_id == institution.id,
        AcademicGroup.name == "CS Year 2 - Section A")) if institution else None
    students = list(db.scalars(select(User).where(User.email.in_(
        f"{name}@demo-college.example" for name in ANSWERS))))
    if group is None or len(students) != len(ANSWERS):
        raise SystemExit("The demo college is not there. Run scripts.seed_demo first. "
                         "Nothing was added.")

    teacher = ensure_user(db, *TEACHER, UserRole.TEACHER)
    ensure_membership(db, institution, teacher, ROLE_MEMBER)
    days = teaching_days(now.date(), len(planned_sessions()))
    before_term = at(days[0] - timedelta(days=4), 5)
    course = Course(
        name="Design and Analysis of Algorithms", code=COURSE_CODE,
        teacher_id=teacher.id, is_active=True, institution_id=institution.id,
        academic_group_id=group.id, semester="Demo Semester 4",
        department="Computer Science", start_date=days[0],
        end_date=days[-1] + timedelta(days=3), classes_per_week=len(TEACHING_DAYS),
        class_duration_minutes=MINUTES,
        description="Demo course for demonstrations. All teaching here is sample data.")
    course.students = students
    db.add(course)
    db.flush()
    document, topics = add_syllabus(db, course, before_term)
    classes = add_plan(db, course, document, topics, days, before_term)
    add_lectures(db, course, classes, topics)
    add_practice(db, course, document, topics, now)
    # One commit, so a failure part-way leaves nothing behind.
    db.commit()
    print(f"  {course.name} ({COURSE_CODE}), taught by {teacher.email}")
    print(f"  {len(topics)} topics, {len(classes)} planned classes, {HELD} held")
    print(f"  {len(CLASSES)} recorded classes, {len(CLASSES) - 1} notes published and "
          f"1 waiting for approval")
    print(f"  sample practice by {len(students)} demo students")
    return True


def main() -> None:
    with Session(engine) as db:
        seed(db)


if __name__ == "__main__":
    main()
