"""The last coat on the prototype's own database, so it reads like a place.

The other seeds label everything "Demo" because they may share a database with real
work. The prototype has a database to itself, so here people get names, the sample
label moves to the institution's name where it is always on screen, and what would
confuse an audience is put right. It also adds what a course gathers in three weeks:
class announcements, a student's flashcards and three past papers.

**All of it is sample data.** Nobody here exists, the papers were written for this
demonstration, and every institution says "(sample)". It refuses to run on any
database whose name does not end in `_demo`.

Runs once. Called by `scripts.prototype`.
"""
import hashlib
import sys
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sqlalchemy import delete, select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.database.database import engine  # noqa: E402
from app.models.academic_structure import AcademicTerm  # noqa: E402
from app.models.announcement import (  # noqa: E402
    KIND_BRING, KIND_TEST, SOURCE_SPOKEN, SOURCE_TEACHER, STATUS_PENDING,
    STATUS_PUBLISHED, Announcement,
)
from app.models.course import Course  # noqa: E402
from app.models.flashcard import Flashcard  # noqa: E402
from app.models.flashcard_deck import FlashcardDeck  # noqa: E402
from app.models.institution import Institution  # noqa: E402
from app.models.lecture import Lecture  # noqa: E402
from app.models.practice_exam import PracticeExam  # noqa: E402
from app.models.question_paper import QuestionPaper  # noqa: E402
from app.models.recording_consent import CourseRecordingNotice  # noqa: E402
from app.models.syllabus import SyllabusTopic  # noqa: E402
from app.models.teaching_plan import PlannedClass, TeachingPlan  # noqa: E402
from app.models.topic_mastery import TopicMastery  # noqa: E402
from app.models.transcript import Transcript  # noqa: E402
from app.models.user import User  # noqa: E402
from app.schemas.question_paper import PaperQuestion  # noqa: E402
from app.schemas.study_plan import GoalCreate  # noqa: E402
from app.services.recording_consent_service import NOTICE_TEXT  # noqa: E402
from app.services.study_plan_service import StudyPlanService  # noqa: E402
from app.services.storage import course_key, get_storage  # noqa: E402
from demo_daa_content import CLASSES  # noqa: E402
from seed_demo_lectures import load_fixtures  # noqa: E402

INSTITUTIONS = {
    "demo-state-college": "Riverbend College of Engineering (sample)",
    "demo-competitive-academy": "Summit Coaching Academy (sample)",
    "demo-public-school": "Lakeside Public School (sample)",
}
PEOPLE = {
    "registrar@demo-college.example": "Meera Krishnan",
    "hod@demo-college.example": "Arvind Rao",
    "kavya@demo-college.example": "Kavya Iyer",
    "professor@demo-college.example": "Suresh Menon",
    "undergrad1@demo-college.example": "Ananya Gupta",
    "undergrad2@demo-college.example": "Rahul Verma",
    "undergrad3@demo-college.example": "Priya Nair",
    "undergrad4@demo-college.example": "Karthik Subramanian",
    "undergrad5@demo-college.example": "Farhan Ali",
    "director@demo-coaching.example": "Neha Kapoor",
    "faculty@demo-coaching.example": "Vikram Shetty",
    "aspirant1@demo-coaching.example": "Ishaan Patel",
    "aspirant2@demo-coaching.example": "Sneha Reddy",
    "aspirant3@demo-coaching.example": "Aditya Joshi",
    "aspirant4@demo-coaching.example": "Diya Banerjee",
    "aspirant5@demo-coaching.example": "Rohan Mathew",
    "principal@demo-school.example": "Lakshmi Pillai",
    "teacher@demo-school.example": "Joseph D'Souza",
    "student1@demo-school.example": "Tara Singh",
    "student2@demo-school.example": "Arjun Das",
    "student3@demo-school.example": "Maya Fernandes",
    "student4@demo-school.example": "Nikhil Bose",
    "student5@demo-school.example": "Zoya Khan",
}
# The student the walkthrough follows: some topics strong, some not.
STUDENT = "undergrad3@demo-college.example"

# year: (question, marks, syllabus topic). Repeated across years, as real ones are.
PAPERS = {
    2023: [
        ("Define Big O, Omega and Theta notation with one example of each.", 5,
         "Asymptotic notation"),
        ("Solve T(n) = 2T(n/2) + n using the master theorem.", 5,
         "Recurrences and the master theorem"),
        ("Trace merge sort on 38, 27, 43, 3, 9, 82, 10 and state its running time.", 10,
         "Merge sort"),
        ("Construct a Huffman tree for a:45, b:13, c:12, d:16, e:9, f:5 and write "
         "the codes.", 10, "Huffman coding"),
        ("Solve the 0/1 knapsack problem for weights 2, 3, 4, 5, values 3, 4, 5, 6 and "
         "capacity 5.", 10, "0/1 knapsack"),
    ],
    2024: [
        ("Solve T(n) = 2T(n/2) + n using the master theorem.", 5,
         "Recurrences and the master theorem"),
        ("Explain the partition step of quicksort and derive its worst-case running "
         "time.", 10, "Quicksort"),
        ("State the greedy choice for activity selection and prove that it is safe.", 10,
         "Activity selection"),
        ("Construct a Huffman tree for a:45, b:13, c:12, d:16, e:9, f:5 and write "
         "the codes.", 10, "Huffman coding"),
        ("Find the longest common subsequence of ABCBDAB and BDCABA.", 10,
         "Longest common subsequence"),
    ],
    2025: [
        ("Arrange these in increasing order of growth: n log n, 2^n, n^2, log n, n!.", 5,
         "Asymptotic notation"),
        ("Explain the partition step of quicksort and derive its worst-case running "
         "time.", 10, "Quicksort"),
        ("Why does the greedy method solve fractional knapsack but fail on 0/1 "
         "knapsack?", 10, "Fractional knapsack"),
        ("Construct a Huffman tree for a:45, b:13, c:12, d:16, e:9, f:5 and write "
         "the codes.", 10, "Huffman coding"),
        ("Run Dijkstra's algorithm from A on the given graph, showing each step.", 10,
         "Dijkstra's algorithm"),
    ],
}
# What Kavya says at the end of the last class. Waiting for approval, like its notes.
HEARD = ("Before you go, we will have a short quiz on greedy algorithms next {day}, "
         "units one to three only.")


def class_days_after(db: Session, course: Course, day) -> list:
    """The course's own coming class days, which already step around holidays."""
    return list(db.scalars(select(PlannedClass.scheduled_on).join(TeachingPlan).where(
        TeachingPlan.course_id == course.id, PlannedClass.scheduled_on > day)
        .order_by(PlannedClass.scheduled_on)))


def quiz_day(days: list, today):
    return next(day for day in days if day >= today + timedelta(days=5))


def name_everything(db: Session) -> None:
    for slug, name in INSTITUTIONS.items():
        place = db.scalar(select(Institution).where(Institution.slug == slug))
        place.name = name
        place.description = "A sample institution. Every person and result is invented."
    for email, name in PEOPLE.items():
        db.scalar(select(User).where(User.email == email)).full_name = name
    for course in db.scalars(select(Course)):
        course.name = course.name.removeprefix("Demo ")
        course.code = course.code.removeprefix("DEMO-")
        course.description = "Sample course. All teaching here is sample data."
        if course.semester:
            course.semester = course.semester.removeprefix("Demo ")
    for lecture in db.scalars(select(Lecture).where(Lecture.title.like("Demo lecture: %"))):
        lecture.title = lecture.title.removeprefix("Demo lecture: ")


def tidy_courses(db: Session, physics: Course, databases: Course) -> None:
    """Two leftovers that only make sense to the people who built them."""
    # Four database lectures were filed under Physics to test the pipeline.
    db.execute(delete(Lecture).where(
        Lecture.course_id == physics.id,
        Lecture.title.in_([item["lecture_title"] for item in load_fixtures()])))
    # Database Systems is planned but not taught yet, so nobody has practised it.
    db.execute(delete(TopicMastery).where(TopicMastery.course_id == databases.id))
    db.execute(delete(PracticeExam).where(PracticeExam.course_id == databases.id))
    databases.students = []


def announce(db: Session, course: Course, now: datetime) -> None:
    last = db.scalar(select(Lecture).where(Lecture.course_id == course.id)
                     .order_by(Lecture.created_at.desc()).limit(1))
    spoken = db.scalar(select(Transcript).where(Transcript.lecture_id == last.id))
    days = class_days_after(db, course, now.date())
    quiz = quiz_day(days, now.date())
    heard = HEARD.format(day=f"{quiz:%A}")
    spoken.content = f"{spoken.content} {heard}"
    told = now - timedelta(days=1)
    # Nine classes are recorded, so the class was told before the first of them.
    db.add(CourseRecordingNotice(course_id=course.id, notice_text=NOTICE_TEXT,
                                 acknowledged_by_id=course.teacher_id))
    db.add_all([
        Announcement(course_id=course.id, lecture_id=last.id, source=SOURCE_SPOKEN,
                     kind=KIND_TEST, heard=heard, happens_on=quiz,
                     text="Short quiz on greedy algorithms. Units 1 to 3 only.",
                     status=STATUS_PENDING),
        Announcement(course_id=course.id, source=SOURCE_TEACHER, kind=KIND_BRING,
                     text="Bring your lab record to the next class. I will sign it.",
                     status=STATUS_PUBLISHED, happens_on=days[0],
                     created_by_id=course.teacher_id, approved_by_id=course.teacher_id,
                     approved_at=told, created_at=told),
    ])


def add_cards(db: Session, course: Course, student: User, topics, now: datetime) -> int:
    """Made from the approved notes' own definitions and questions, word for word."""
    deck = FlashcardDeck(user_id=student.id, course_id=course.id,
                         name="Definitions to remember")
    db.add(deck)
    db.flush()
    lectures = {row.title: row for row in db.scalars(
        select(Lecture).where(Lecture.course_id == course.id))}
    count = 0
    for content in CLASSES[:-1]:
        note = content["note"]
        cards = [("definition", item["term"], item["definition"], deck.id)
                 for section in note["sections"] for item in section["definitions"]]
        cards += [("question_answer", item["question"], item["answer"], None)
                  for item in note["questions_and_answers"]]
        for kind, front, back, deck_id in cards:
            count += 1
            db.add(Flashcard(
                user_id=student.id, course_id=course.id, deck_id=deck_id, kind=kind,
                topic_id=topics[content["topic"]].id, origin="lecture",
                lecture_id=lectures[content["topic"]].id, front=front, back=back,
                due_at=now - timedelta(minutes=count)))
    return count


def paper_pdf(path: Path, year: int, course: str, questions) -> None:
    import pymupdf

    with pymupdf.open() as document:
        page = document.new_page()
        html = (f"<h2>{course}</h2><p><b>End-semester examination {year}</b><br>"
                "Sample paper written for a demonstration. Not a real examination.</p>"
                + "".join(f"<p>{number}. {text} [{marks} marks]</p>" for
                          number, (text, marks, _) in enumerate(questions, 1)))
        page.insert_htmlbox(pymupdf.Rect(60, 60, 535, 780), html,
                            css="* {font-family: serif; font-size: 12px; line-height: 1.5}"
                                " h2 {font-size: 18px}")
        document.save(path)


def add_papers(db: Session, course: Course, student: User, topics, now: datetime) -> None:
    document_id = next(iter(topics.values())).syllabus_document_id
    with tempfile.TemporaryDirectory() as folder:
        for year, questions in PAPERS.items():
            path = Path(folder) / f"{year}.pdf"
            paper_pdf(path, year, course.name, questions)
            key = course_key(course.institution_id, course.id, "question-papers",
                             f"sample-{year}.pdf")
            get_storage().put(key, path, content_type="application/pdf")
            db.add(QuestionPaper(
                user_id=student.id, course_id=course.id, exam_year=year,
                filename=f"Sample end-semester paper {year}.pdf", storage_path=key,
                sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                syllabus_document_id=document_id, warnings=[], created_at=now,
                questions=[PaperQuestion(
                    text=text, page=1, number=str(number), marks=marks,
                    topic_id=topics[topic].id, topic_title=topic,
                ).model_dump(mode="json") for number, (text, marks, topic)
                    in enumerate(questions, 1)]))


def seed(db: Session, now: datetime | None = None) -> bool:
    if not str(db.get_bind().url.database).endswith("_demo"):
        raise SystemExit("This seed renames people, so it runs only on a database whose "
                         "name ends in _demo. Nothing was changed.")
    now = now or datetime.now(UTC)
    courses = {course.code: course for course in db.scalars(select(Course))}
    if "DEMO-COL-DAA" not in courses:
        print("  already done; nothing was changed")
        return False
    course = courses["DEMO-COL-DAA"]
    student = db.scalar(select(User).where(User.email == STUDENT))
    topics = {topic.title: topic for topic in db.scalars(
        select(SyllabusTopic).where(SyllabusTopic.course_id == course.id))}
    tidy_courses(db, courses["DEMO-COA-PHY"], courses["DEMO-COL-DBMS"])
    announce(db, course, now)
    cards = add_cards(db, course, student, topics, now)
    add_papers(db, course, student, topics, now)
    name_everything(db)
    term = db.scalar(select(AcademicTerm).where(AcademicTerm.name == "Semester 4"))
    term.start_date, term.end_date = course.start_date, course.end_date
    db.commit()
    # Planned by the app's own scheduler, which needs the finished course.
    StudyPlanService(db, student).create(GoalCreate(
        course_id=course.id, title="Greedy algorithms quiz", kind="exam",
        topic_ids=[topics[name].id for name in (
            "Quicksort", "Activity selection", "Fractional knapsack")],
        start_date=now.date(), deadline=quiz_day(
            class_days_after(db, course, now.date()), now.date()),
        minutes_per_item=30, daily_minutes=60))
    db.commit()
    print(f"  named {len(PEOPLE)} people; {cards} flashcards and {len(PAPERS)} papers "
          f"for {student.full_name}")
    return True


def main() -> None:
    with Session(engine) as db:
        seed(db)


if __name__ == "__main__":
    main()
