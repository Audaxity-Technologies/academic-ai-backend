"""A second coaching course that is genuinely behind, so oversight has something to see.

The physics course seeded by `seed_jee_physics` is in good order: every lecture taught
has approved notes. That is the right default and a useless demonstration — the delivery
dashboard's whole purpose is the courses that need attention, and with nothing flagged
there is no way to exercise the finding, the wording, or the notify button.

So this adds one chemistry course in the state a real one drifts into: lectures recorded,
notes written but never approved, and then three weeks of silence. Both are ordinary and
both matter — an unapproved note means the class happened and the students cannot revise
it.

Everything here is *teaching* state: courses, lectures, and notes with a status. No
student answer, score, mastery row or attendance record is fabricated, because those
would be claims about people rather than about material.

Idempotent.

    .venv/Scripts/python.exe -m scripts.seed_delivery_demo
"""
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.core.constants import (  # noqa: E402
    LectureSourceType, LectureStatus, NoteStatus,
)
from app.database.database import engine  # noqa: E402
from app.models.course import Course  # noqa: E402
from app.models.lecture import Lecture  # noqa: E402
from app.models.note import Note  # noqa: E402

PHYSICS_CODE = "DEMO-COA-PHY"
CHEM_CODE = "DEMO-COA-CHE"

# Taught weekly, then nothing for three weeks. Against a course whose own median gap is
# seven days, that reads as unusual rather than merely long — which is the distinction
# the dashboard is built to make.
LECTURES = [
    ("Chemical equilibrium 1: Le Chatelier's principle", 38, NoteStatus.APPROVED),
    ("Chemical equilibrium 2: The equilibrium constant", 31, NoteStatus.APPROVED),
    ("Chemical equilibrium 3: Reaction quotient", 24, NoteStatus.DRAFT),
    ("Chemical equilibrium 4: Solubility product", 17, NoteStatus.DRAFT),
    ("Chemical equilibrium 5: Common ion effect", 10, NoteStatus.DRAFT),
]


def note_body(title: str) -> dict:
    """Enough of a note to be real material, without pretending to be a full lecture."""
    topic = title.split(": ", 1)[-1]
    return {
        "title": topic,
        "summary": f"{topic}, and how it is examined.",
        "learning_objectives": [f"Apply {topic.lower()} to a numerical problem"],
        "sections": [{
            "heading": topic,
            "explanation": (
                f"{topic} is examined almost every year, usually as a calculation "
                "rather than as a definition. Learn the form of the question before "
                "the wording of the rule."
            ),
            "formulas": [],
            "definitions": [],
            "examples": [],
            "instructor_emphasis": [
                "Read the units before you start. Half the lost marks in this "
                "chapter are unit errors, not chemistry errors.",
            ],
            "common_misconceptions": [
                "That equilibrium means the concentrations are equal. It means the "
                "rates are equal, which is a different statement.",
            ],
        }],
        "questions_and_answers": [],
        "revision_summary": None,
    }


def main() -> None:
    with Session(engine) as db:
        physics = db.scalar(select(Course).where(Course.code == PHYSICS_CODE))
        if physics is None:
            raise SystemExit(
                f"{PHYSICS_CODE} not found. Run scripts/seed_demo.py and "
                "scripts/seed_jee_physics.py first."
            )

        course = db.scalar(select(Course).where(Course.code == CHEM_CODE))
        if course is None:
            # Same teacher, batch and institution as the physics course, so the
            # dashboard has two courses under one person to compare.
            course = Course(
                code=CHEM_CODE, name="Demo Chemistry",
                description="Demo course for delivery oversight.",
                teacher_id=physics.teacher_id,
                institution_id=physics.institution_id,
                academic_group_id=physics.academic_group_id,
                is_active=True,
            )
            db.add(course)
            db.flush()
            # The same students, so a delivery problem has a visible size.
            course.students = list(physics.students)

        now = datetime.now(UTC)
        for title, days_ago, status in LECTURES:
            when = now - timedelta(days=days_ago)
            lecture = db.scalar(select(Lecture).where(
                Lecture.course_id == course.id, Lecture.title == title))
            if lecture is None:
                lecture = Lecture(
                    course_id=course.id, title=title,
                    source_type=LectureSourceType.TRANSCRIPT,
                    status=LectureStatus.COMPLETED,
                    created_at=when, updated_at=when,
                )
                db.add(lecture)
                db.flush()
            else:
                lecture.created_at = when

            note = db.scalar(select(Note).where(Note.lecture_id == lecture.id))
            body = note_body(title)
            if note is None:
                note = Note(lecture_id=lecture.id, title=body["title"],
                            content=body, status=status,
                            created_at=when, updated_at=when)
                db.add(note)
            else:
                note.content = body
                note.status = status
                note.updated_at = when

        db.commit()

        approved = sum(1 for _, _, status in LECTURES
                       if status == NoteStatus.APPROVED)
        print(f"Seeded {course.code} — {len(LECTURES)} lectures, "
              f"{approved} published, {len(LECTURES) - approved} awaiting approval")
        print(f"  last lecture {LECTURES[-1][1]} days ago, so it also reads as silent")
        print("  no student answers, scores or mastery were created")


if __name__ == "__main__":
    main()
