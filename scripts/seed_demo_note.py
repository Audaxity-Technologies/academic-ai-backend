"""Give the demo school course a lecture and a fully-formed set of notes.

The other seed creates structure, people and courses but deliberately no student answers,
because synthetic assessment data presented as student performance would be a lie. A
*note* is different: it is teaching material, not a claim about anyone's learning, and
without one there is nothing to demonstrate the product's central feature on.

So this writes one lecture with a transcript and one note that exercises every field the
format has — sections, formulas, a diagram, definitions, a worked example, what the
teacher stressed, and what students get wrong — which is what the notes reader and
lecture mode are built to show.

Idempotent, and everything it creates is named `Demo`.

    python -m scripts.seed_demo_note
"""
import sys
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
from app.models.transcript import Transcript  # noqa: E402

COURSE_CODE = "DEMO-SCH-MATH"
LECTURE_TITLE = "Demo lecture: Quadratic equations"

TRANSCRIPT = """
Right, settle down. Today we are doing quadratic equations, and specifically how to
solve them, because this comes up in every paper you will ever sit.
A quadratic is any equation where the highest power is two. That is the whole definition.
Now, there are three ways to solve one, and the exam will not tell you which to use.
Factorising is fastest when it works. Completing the square is what you use when you need
the turning point. And the formula always works, which is why people lean on it.
Here is the thing I want you to remember. The discriminant, b squared minus four a c,
tells you how many solutions there are before you do any work at all. Positive, two
solutions. Zero, one. Negative, none in the real numbers.
The mistake I see every single year is people forgetting the plus-or-minus in the
formula. You lose half the marks and you have done all the hard work. Write both.
One more thing. People think if you cannot factorise it, you have done something wrong.
You have not. Most quadratics do not factorise neatly. That is what the formula is for.
""".strip()

NOTE = {
    "title": "Quadratic equations",
    "summary": "A quadratic has a highest power of two. There are three routes to a "
               "solution, and the discriminant tells you how many solutions exist "
               "before you commit to any of them.",
    "learning_objectives": [
        "Recognise a quadratic equation from its highest power",
        "Choose between factorising, completing the square, and the formula",
        "Use the discriminant to predict the number of real solutions",
    ],
    "sections": [
        {
            "heading": "What makes an equation quadratic",
            "explanation": "An equation is quadratic when the highest power of the "
                           "unknown is two. Written in standard form it is "
                           "ax^2 + bx + c = 0, where a is not zero. If a were zero the "
                           "x^2 term would vanish and you would be left with a linear "
                           "equation instead.",
            "formulas": ["ax^2 + bx + c = 0"],
            "diagram": {
                "type": "flowchart",
                "mermaid_code": (
                    "graph TD\n"
                    "  A[\"Equation\"] --> B{\"Highest power?\"}\n"
                    "  B -->|\"one\"| C[\"Linear\"]\n"
                    "  B -->|\"two\"| D[\"Quadratic\"]\n"
                    "  B -->|\"three\"| E[\"Cubic\"]"
                ),
            },
            "definitions": [
                {"term": "Standard form",
                 "definition": "ax^2 + bx + c = 0, with a not equal to zero"},
                {"term": "Coefficient",
                 "definition": "The number multiplying a term, so a, b and c here"},
            ],
            "examples": [
                {"description": "Spotting one in disguise",
                 "illustration": "x(x + 3) = 10 looks linear until you expand it to "
                                 "x^2 + 3x - 10 = 0"},
            ],
            "instructor_emphasis": [
                "If a is zero it is not quadratic at all, and that catches people out "
                "in the first line of a question.",
            ],
            "common_misconceptions": [
                "That an equation has to be written in standard form already to be "
                "quadratic. It usually is not, and rearranging is step one.",
            ],
        },
        {
            "heading": "Three routes to a solution",
            "explanation": "Factorising is the quickest when the numbers cooperate. "
                           "Completing the square is the one that also hands you the "
                           "turning point, so reach for it when a question asks about "
                           "minimum or maximum values. The quadratic formula works on "
                           "every quadratic without exception, which is why it is the "
                           "safe choice under time pressure.",
            "formulas": ["x = \\frac{-b \\pm \\sqrt{b^2 - 4ac}}{2a}"],
            "diagram": {
                "type": "flowchart",
                "mermaid_code": (
                    "graph LR\n"
                    "  S[\"Quadratic\"] --> F{\"Factorises?\"}\n"
                    "  F -->|\"yes\"| G[\"Factorise\"]\n"
                    "  F -->|\"no\"| H{\"Need turning point?\"}\n"
                    "  H -->|\"yes\"| I[\"Complete the square\"]\n"
                    "  H -->|\"no\"| J[\"Use the formula\"]"
                ),
            },
            "definitions": [
                {"term": "Completing the square",
                 "definition": "Rewriting as a(x + p)^2 + q, which exposes the turning "
                               "point at (-p, q)"},
            ],
            "examples": [
                {"description": "When factorising is obviously faster",
                 "illustration": "x^2 - 5x + 6 = 0 factorises to (x - 2)(x - 3) = 0 by "
                                 "inspection, so x = 2 or x = 3"},
            ],
            "instructor_emphasis": [
                "Forgetting the plus-or-minus in the formula costs half the marks after "
                "you have done all of the hard work. Write both roots.",
            ],
            "common_misconceptions": [
                "That failing to factorise means you made a mistake. Most quadratics do "
                "not factorise neatly, which is precisely what the formula is for.",
            ],
        },
        {
            "heading": "The discriminant tells you what to expect",
            "explanation": "The discriminant is the part under the square root: "
                           "b^2 - 4ac. Its sign decides how many real solutions exist, "
                           "and you can read it off before doing any other work. "
                           "Positive gives two distinct solutions, zero gives one "
                           "repeated solution, and negative gives none in the real "
                           "numbers.",
            "formulas": ["\\Delta = b^2 - 4ac"],
            "diagram": {
                "type": "flowchart",
                "mermaid_code": (
                    "graph TD\n"
                    "  D[\"b squared minus 4ac\"] --> P{\"Sign?\"}\n"
                    "  P -->|\"positive\"| TWO[\"Two real solutions\"]\n"
                    "  P -->|\"zero\"| ONE[\"One repeated solution\"]\n"
                    "  P -->|\"negative\"| NONE[\"No real solutions\"]"
                ),
            },
            "definitions": [
                {"term": "Discriminant",
                 "definition": "b^2 - 4ac, the expression under the square root in the "
                               "quadratic formula"},
            ],
            "examples": [
                {"description": "Checking before solving",
                 "illustration": "For x^2 + x + 1 = 0 the discriminant is 1 - 4 = -3, "
                                 "so stop: there are no real solutions to find"},
            ],
            "instructor_emphasis": [
                "Check the discriminant first. It takes ten seconds and tells you "
                "whether there is anything to find.",
            ],
            "common_misconceptions": [
                "That a negative discriminant means the question is wrong. It means the "
                "curve never crosses the x-axis, which is a real answer in itself.",
            ],
        },
    ],
    "questions_and_answers": [
        {"question": "Why must a be non-zero in a quadratic?",
         "answer": "If a were zero the x^2 term would disappear, leaving bx + c = 0, "
                   "which is linear."},
        {"question": "What does a discriminant of zero tell you?",
         "answer": "There is exactly one real solution, a repeated root, and the curve "
                   "touches the x-axis at a single point."},
        {"question": "When is completing the square the better choice?",
         "answer": "When the question also wants the turning point, since that form "
                   "exposes it directly."},
    ],
    "revision_summary": "Rearrange into standard form, check the discriminant, then "
                        "pick your route. Never drop the plus-or-minus.",
}


def main() -> None:
    with Session(engine) as db:
        course = db.scalar(select(Course).where(Course.code == COURSE_CODE))
        if course is None:
            print(f"Course {COURSE_CODE} not found. Run scripts/seed_demo.py first.")
            raise SystemExit(1)

        lecture = db.scalar(select(Lecture).where(
            Lecture.course_id == course.id, Lecture.title == LECTURE_TITLE))
        if lecture is None:
            lecture = Lecture(course_id=course.id, title=LECTURE_TITLE,
                              source_type=LectureSourceType.TRANSCRIPT,
                              status=LectureStatus.COMPLETED, language="en")
            db.add(lecture)
            db.flush()
            print(f"created lecture {lecture.id}")
        else:
            print(f"lecture already present: {lecture.id}")

        if not db.scalar(select(Transcript).where(
                Transcript.lecture_id == lecture.id)):
            db.add(Transcript(lecture_id=lecture.id, content=TRANSCRIPT, language="en"))
            print("added the transcript")

        note = db.scalar(select(Note).where(Note.lecture_id == lecture.id))
        if note is None:
            note = Note(lecture_id=lecture.id, title=NOTE["title"], content=NOTE,
                        status=NoteStatus.APPROVED)
            db.add(note)
            print("created the note, approved so students can read it")
        else:
            # Keep the content current without changing anyone's approval decision.
            note.content = NOTE
            note.title = NOTE["title"]
            print(f"note already present: {note.id} ({note.status})")

        db.commit()
        db.refresh(note)
        print()
        print(f"note id   : {note.id}")
        print(f"course    : {course.code} ({course.id})")
        print(f"sections  : {len(NOTE['sections'])}, each with a diagram and a formula")
        print("open it at: /workspace/notes/" + str(note.id))


if __name__ == "__main__":
    main()
