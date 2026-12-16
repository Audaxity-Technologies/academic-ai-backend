"""Give the demo college some student progress, and a head of department to look at it.

Why this exists. The administration pages report how a class is doing from graded
practice. No demo student had practised, so the pages had nothing to show, and no demo
account was a head of department, so that view could not be opened at all.

**All of it is sample data.** Five demonstration students answer two practice sets each
on the demo Database Systems course. The questions are real ones about its syllabus and
every explanation starts with "Sample question." The wrong answers are invented, about
invented people. Never run this where real students are enrolled.

The answers are marked by the same code that marks a real submission, and mastery is
then worked out from them by the same engine. No score is written here by hand.

Idempotent: each practice set has a fixed id, so running it again adds nothing. Nothing
is deleted and no row it did not create is changed. The overview counts practice from
the last 14 days, so "practising" falls to zero two weeks after this is first run.

Run `scripts.seed_demo` and `scripts.seed_teaching_demo` first, then:

    python -m scripts.seed_student_progress_demo
"""
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid5

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.core.constants import UserRole  # noqa: E402
from app.database.database import engine  # noqa: E402
from app.models.academic_structure import (  # noqa: E402
    ROLE_DEPARTMENT_HEAD,
    SCOPE_DEPARTMENT,
    STATUS_ACTIVE,
    Department,
    InstitutionRoleAssignment,
)
from app.models.course import Course  # noqa: E402
from app.models.institution import ROLE_MEMBER, Institution  # noqa: E402
from app.models.practice_exam import PracticeExam  # noqa: E402
from app.models.syllabus import SyllabusTopic  # noqa: E402
from app.models.user import User  # noqa: E402
from app.schemas.practice_exam import ExamAnswer, GeneratedQuestion  # noqa: E402
from app.services.practice_exam_service import grade  # noqa: E402
from app.services.question_mapping_service import sync_exam_mappings  # noqa: E402
from app.services.syllabus_alignment_service import active_version  # noqa: E402
from app.services.topic_mastery_service import recompute_course_mastery  # noqa: E402
from seed_demo import ensure_membership, ensure_user  # noqa: E402

COURSE_CODE = "DEMO-COL-DBMS"
HOD_EMAIL = "hod@demo-college.example"
NAMESPACE = UUID("5b0f6c1e-6d0e-4b53-9a3f-0d9b7d0f2c11")
FILES, MODEL, KEYS, SELECT, JOINS = (
    "Why databases replaced flat files", "The relational model",
    "Keys and constraints", "Declarative querying with SELECT",
    "Joins across relations",
)

# topic: four of (prompt, options, index of the right one, explanation)
QUESTIONS = {
    FILES: [
        ("A customer's address is kept in three separate files. What is the main risk?",
         ["The copies can disagree after an update", "The files cannot be opened",
          "The address is encrypted", "Queries become declarative"], 0,
         "Updating one copy and not the others leaves the data inconsistent."),
        ("Two clerks save changes to the same file at once and one change vanishes. "
         "What is this called?",
         ["Normalisation", "A lost update", "A foreign key", "A projection"], 1,
         "Without concurrency control the later save overwrites the earlier one."),
        ("What does a database system provide that a folder of files does not?",
         ["Larger disks", "Faster typing", "Central enforcement of integrity rules",
          "Automatic backups to paper"], 2,
         "Rules live in one place and apply to every program that writes data."),
        ("Why does redundancy make an update slower as well as riskier?",
         ["Every copy must be found and changed", "Files are read-only",
          "SQL forbids it", "Indexes are removed"], 0,
         "The work grows with the number of copies."),
    ],
    MODEL: [
        ("In the relational model, what is a tuple?",
         ["A column", "A row", "A table", "A data type"], 1,
         "A relation is a set of tuples, and each tuple is one row."),
        ("What does the domain of an attribute describe?",
         ["The server it is on", "The values it may take", "Its position in the table",
          "Who may read it"], 1, "A domain is the set of permitted values."),
        ("Why does a relation have no duplicate tuples?",
         ["Disks reject them", "SQL sorts them away", "A relation is a set",
          "Columns are ordered"], 2, "A set holds each member once."),
        ("Student(roll_no, name, branch) has 60 rows. What is its degree?",
         ["60", "3", "20", "180"], 1,
         "Degree counts attributes. Cardinality counts rows."),
    ],
    KEYS: [
        ("Which property must every candidate key have besides uniqueness?",
         ["It is numeric", "It is minimal", "It is indexed", "It is one column"], 1,
         "Removing any attribute from a candidate key must break uniqueness."),
        ("Entity integrity says that a primary key value...",
         ["may repeat", "may be null once", "may not be null", "must be a number"], 2,
         "A null key could not identify its row."),
        ("Enrolment(roll_no, course_id) refers to Student(roll_no). A row is added for "
         "a student who does not exist. Which rule stops it?",
         ["Referential integrity", "Entity integrity", "A domain constraint",
          "Normalisation"], 0,
         "A foreign key must match an existing key value or be null."),
        ("{roll_no, name} is unique and roll_no alone is also unique. What is "
         "{roll_no, name}?",
         ["A candidate key", "A superkey but not a candidate key", "A foreign key",
          "Not a key of any kind"], 1,
         "It is unique but not minimal, so it is only a superkey."),
    ],
    SELECT: [
        ("Which clause chooses the rows a query returns?",
         ["SELECT", "WHERE", "ORDER BY", "FROM"], 1, "WHERE filters rows."),
        ("What does calling SQL declarative mean?",
         ["You say what you want, not how to find it", "Variables come first",
          "It runs line by line", "It has no keywords"], 0,
         "The database chooses how to carry the query out."),
        ("Which query lists names alphabetically?",
         ["SELECT name FROM s GROUP BY name ASC", "SELECT name FROM s ORDER BY name",
          "SELECT name FROM s WHERE name ASC", "SORT name FROM s"], 1,
         "ORDER BY sorts, ascending unless told otherwise."),
        ("SELECT branch FROM Student returns CS twelve times. How is it returned once?",
         ["SELECT DISTINCT branch", "SELECT ONE branch", "WHERE branch = 1",
          "ORDER BY branch"], 0,
         "SQL keeps duplicates in a result unless DISTINCT is used."),
    ],
    JOINS: [
        ("Which join keeps students who are enrolled in nothing?",
         ["Student INNER JOIN Enrolment", "Student LEFT JOIN Enrolment",
          "Student CROSS JOIN Enrolment", "Enrolment LEFT JOIN Student"], 1,
         "A left join keeps every row of the table on the left."),
        ("In a left join, what fills the right-hand columns of an unmatched row?",
         ["Zero", "An empty string", "NULL", "The previous row's values"], 2,
         "There is no matching row, so the values are unknown."),
        ("Tables of 50 and 20 rows are joined with no condition. How many rows result?",
         ["20", "50", "70", "1000"], 3,
         "Every row pairs with every other: 50 x 20."),
        ("A LEFT JOIN is followed by WHERE e.grade = 'A'. What happens to the unmatched "
         "students?",
         ["They are kept with NULL", "They are removed", "They get grade A",
          "The query fails"], 1,
         "NULL = 'A' is not true, so the filter undoes the outer join."),
    ],
}

# Right (1) or wrong (0) per student, for the four questions of each topic. Chosen so
# the class splits, and so keys and joins are where most of it struggles.
ANSWERS = {
    "undergrad1": {FILES: "1111", MODEL: "1111", KEYS: "1101", SELECT: "1111",
                   JOINS: "0111"},
    "undergrad2": {FILES: "1111", MODEL: "1101", KEYS: "0110", SELECT: "1111",
                   JOINS: "0110"},
    "undergrad3": {FILES: "1011", MODEL: "1110", KEYS: "0101", SELECT: "1011",
                   JOINS: "0010"},
    "undergrad4": {FILES: "1101", MODEL: "0110", KEYS: "0100", SELECT: "1110",
                   JOINS: "0100"},
    "undergrad5": {FILES: "0101", MODEL: "0100", KEYS: "0000", SELECT: "0110",
                   JOINS: "0000"},
}
# Two sittings: the first two questions of every topic, then the last two. Days before
# today, offset per student so the class did not all practise on one evening.
SITTINGS = ((0, 10), (2, 3))


def head_of_department(db: Session, course: Course) -> None:
    institution = db.get(Institution, course.institution_id)
    department = db.scalar(select(Department).where(
        Department.institution_id == institution.id,
        Department.name == "Computer Science"))
    if department is None:
        print("  ! No Computer Science department; skipping the head of department")
        return
    user = ensure_user(db, HOD_EMAIL, "Demo Head of Department", UserRole.TEACHER)
    membership = ensure_membership(db, institution, user, ROLE_MEMBER)
    if db.scalar(select(InstitutionRoleAssignment).where(
            InstitutionRoleAssignment.user_id == user.id,
            InstitutionRoleAssignment.department_id == department.id)) is None:
        db.add(InstitutionRoleAssignment(
            institution_id=institution.id, user_id=user.id, membership_id=membership.id,
            role=ROLE_DEPARTMENT_HEAD, scope_type=SCOPE_DEPARTMENT,
            department_id=department.id, status=STATUS_ACTIVE))
    print(f"  head of {department.name}: {HOD_EMAIL}")


def stored_question(topic_id, entry) -> dict:
    """The question as the generator would have stored it, checked by its own schema."""
    prompt, options, correct, explanation = entry
    question = GeneratedQuestion(
        topic_id=topic_id, prompt=prompt, options=options, correct_index=correct,
        explanation=f"Sample question. {explanation}", difficulty="medium")
    return {**question.model_dump(mode="json", exclude={"source_numbers"}),
            "lecture_ids": []}


def practice(db: Session, course: Course, student: User, marks: dict,
             topics: dict[str, SyllabusTopic], offset: int) -> int:
    added = 0
    for start, days_ago in SITTINGS:
        exam_id = uuid5(NAMESPACE, f"{student.email}:{start}")
        if db.get(PracticeExam, exam_id):
            continue
        questions, answers = [], []
        for title, entries in QUESTIONS.items():
            for index in (start, start + 1):
                question = stored_question(topics[title].id, entries[index])
                right = question["correct_index"]
                questions.append(question)
                answers.append(ExamAnswer(
                    choice=right if marks[title][index] == "1" else (right + 1) % 4,
                    seconds=35 + 5 * index))
        began = datetime.now(UTC) - timedelta(days=days_ago, hours=offset)
        exam = PracticeExam(id=exam_id, user_id=student.id, course_id=course.id,
                            difficulty="medium", duration_minutes=None,
                            questions=questions, created_at=began)
        exam.result = grade(exam, answers,
                            began + timedelta(minutes=12)).model_dump(mode="json")
        db.add(exam)
        db.flush()
        sync_exam_mappings(db, exam)
        added += 1
    return added


def seed(db: Session) -> None:
    course = db.scalar(select(Course).where(Course.code == COURSE_CODE))
    version = active_version(db, course.id) if course else None
    if version is None:
        raise SystemExit(f"{COURSE_CODE} has no confirmed syllabus. Run "
                         "scripts.seed_demo and scripts.seed_teaching_demo first.")
    topics = {topic.title: topic for topic in db.scalars(
        select(SyllabusTopic).where(SyllabusTopic.syllabus_document_id == version))}
    missing = QUESTIONS.keys() - topics.keys()
    if missing:
        raise SystemExit("The active syllabus is not the demo one; it has no topic "
                         f"called: {', '.join(sorted(missing))}. Nothing was added.")

    head_of_department(db, course)
    added = 0
    for offset, (name, marks) in enumerate(ANSWERS.items()):
        student = db.scalar(select(User).where(
            User.email == f"{name}@demo-college.example"))
        if student is None:
            raise SystemExit(f"{name}@demo-college.example not found. "
                             "Run scripts.seed_demo first. Nothing was added.")
        added += practice(db, course, student, marks, topics, offset)
        recompute_course_mastery(db, student.id, course.id, version, commit=False)
    # One commit, so a failure part-way leaves nothing behind.
    db.commit()
    print(f"  {added} sample practice sets added for {len(ANSWERS)} demo students"
          if added else "  sample practice already present; nothing added")


def main() -> None:
    with Session(engine) as db:
        seed(db)


if __name__ == "__main__":
    main()
