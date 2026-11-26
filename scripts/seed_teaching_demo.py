"""Give the demo college course a confirmed syllabus, an approved teaching plan and
real class materials, so the teacher workspace has something in it on a fresh machine.

Why this exists. Reaching the class workspace normally means uploading a syllabus,
parsing it, approving a plan and generating material — four steps and a dozen model
calls. On a new checkout that is a long way to go before you can see whether the
feature works at all, and it costs API credits to find out.

What is synthetic and what is not. The syllabus hierarchy, the class allocation and
the slide and lesson content here are written by hand, clearly as demonstration
material. The PDF and the .pptx are NOT faked: they are produced by the product's own
renderers from that content, so the files this script leaves behind are the same
artefacts a teacher would download. Nothing here calls a model, so it is free and
deterministic.

It therefore seeds the one state the rest of the planner is hard to judge without: a
course where the syllabus is confirmed, the plan is approved, and class 1 already has
a teaching PDF and a deck you can open.

Idempotent. Everything it touches belongs to the `DEMO-COL-DBMS` course created by
`scripts/seed_demo`, every record it adds is marked as demonstration material, and it
never overwrites a syllabus version or plan that a person confirmed or approved
themselves.

    python -m scripts.seed_demo          # first, for the institutions and courses
    python -m scripts.seed_teaching_demo

Needs the migrations applied and, for the embeddings on the syllabus topics, the
sentence-transformers model available. If the model cannot be loaded the topics are
seeded without embeddings and the script says so: everything in the teacher workspace
still works, and only student course-search would need a later re-index.
"""
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.ai.export.teaching_pdf import render_teaching_pdf  # noqa: E402
from app.ai.materials.ppt_builder import build_deck  # noqa: E402
from app.database.database import engine  # noqa: E402
from app.models.course import Course  # noqa: E402
from app.models.syllabus import SyllabusTopic  # noqa: E402
from app.models.syllabus_document import SyllabusDocument  # noqa: E402
from app.models.syllabus_unit import SyllabusUnit  # noqa: E402
from app.models.teaching_plan import (  # noqa: E402
    CLASS_PLANNED,
    KIND_LECTURE,
    KIND_REVISION,
    MATERIAL_READY,
    PLAN_APPROVED,
    ClassMaterial,
    PlannedClass,
    PlannedClassTopic,
    TeachingPlan,
)
from app.schemas.class_material import DeckSpec, TeachingDocument  # noqa: E402
from app.services.class_material_service import MATERIAL_DIR  # noqa: E402

COURSE_CODE = "DEMO-COL-DBMS"
DEMO = "Demo"

# A small but real-shaped syllabus: two units, five teachable topics, with official
# hours on the units so the planner demonstrates "from the syllabus" rather than
# "estimated". Deliberately short — this is a fixture, not a curriculum.
HIERARCHY = {
    "subject_name": f"{DEMO} Database Systems",
    "course_code": COURSE_CODE,
    "references": [],
    "learning_outcomes": [
        "Model data with the relational model",
        "Write and reason about SQL queries",
    ],
    "assessment": [],
    "needs_review": False,
    "review_reason": None,
    "units": [
        {
            "title": "Unit I: Foundations of the Relational Model",
            "number": "1",
            "description": None,
            "pages": [],
            "hours": 4.0,
            "topics": [
                {"title": "Why databases replaced flat files", "number": "1.1",
                 "description": "Redundancy, concurrent access and integrity.",
                 "pages": [], "hours": None, "subtopics": []},
                {"title": "The relational model", "number": "1.2",
                 "description": "Relations, tuples, attributes and domains.",
                 "pages": [], "hours": None,
                 "subtopics": [
                     {"title": "Keys and constraints", "number": "1.2.1",
                      "description": None, "pages": [], "hours": None,
                      "subtopics": []},
                 ]},
            ],
        },
        {
            "title": "Unit II: Querying with SQL",
            "number": "2",
            "description": None,
            "pages": [],
            "hours": 6.0,
            "topics": [
                {"title": "Declarative querying with SELECT", "number": "2.1",
                 "description": "Projection, selection and ordering.",
                 "pages": [], "hours": None, "subtopics": []},
                {"title": "Joins across relations", "number": "2.2",
                 "description": "Inner, outer and the cost of joining.",
                 "pages": [], "hours": None, "subtopics": []},
            ],
        },
    ],
}

# Class 1's deck. Follows the standard shape the generator targets, so the seeded
# example and a generated one look like the same product.
DECK = {
    "title": f"{DEMO} DBMS - Class 1: Why databases replaced flat files",
    "subtitle": "Redundancy, concurrency and integrity",
    "slides": [
        {"layout": "title", "heading": "Class 1: why databases replaced flat files",
         "bullets": [], "minutes": 2, "visual": None,
         "speaker_notes": "Open by asking who has emailed a spreadsheet around a team."},
        {"layout": "agenda", "heading": "Today's plan and timing",
         "bullets": ["Three problems with files - 20 min",
                     "What a database guarantees - 20 min",
                     "Worked example and questions - 15 min"],
         "minutes": 3, "visual": None,
         "speaker_notes": "Read the agenda out; come back to it at the end."},
        {"layout": "objectives", "heading": "What you will be able to do",
         "bullets": ["Name three failures of file storage",
                     "Explain what a transaction guarantees",
                     "Decide when a database is warranted"],
         "minutes": 3, "visual": None,
         "speaker_notes": "These are the three things the class is assessed on."},
        {"layout": "concept", "heading": "Files duplicate data, and copies diverge",
         "bullets": ["Same customer in three files",
                     "One update, two stale copies",
                     "No single source of truth"],
         "minutes": 6, "visual": None,
         "speaker_notes": "Use the team spreadsheet example. Ask what happens when two "
                          "people edit it at once."},
        {"layout": "mechanism", "heading": "Concurrent writes without locking lose data",
         "bullets": ["Two readers, one writer wins",
                     "Last write silently overwrites",
                     "Lost update is the classic failure"],
         "minutes": 7, "visual": "Draw a timeline with two clerks reading the same "
                                 "balance, both writing, and the second overwriting "
                                 "the first.",
         "speaker_notes": "Walk the timeline on the board slowly. This is the moment "
                          "the need for transactions lands."},
        {"layout": "example", "heading": "Two clerks, one balance, one lost payment",
         "bullets": ["Balance 1000, two payments of 100",
                     "Both read 1000, both write 900",
                     "Final balance wrong by 100"],
         "minutes": 8, "visual": None,
         "speaker_notes": "Do the arithmetic out loud. Students remember the missing "
                          "hundred rupees."},
        {"layout": "question", "heading": "Where else would a lost update bite?",
         "bullets": ["Seat booking for one seat?",
                     "Two admissions clerks, one slot?"],
         "minutes": 4, "visual": None,
         "speaker_notes": "Wait for answers. Expect ticketing and seat allocation."},
        {"layout": "mistakes", "heading": "A database is not just a faster file",
         "bullets": ["Speed is not the reason",
                     "Guarantees are the reason"],
         "minutes": 3, "visual": None,
         "speaker_notes": "Correct this early; it shapes how they read the whole unit."},
        {"layout": "summary", "heading": "Three guarantees worth remembering",
         "bullets": ["One source of truth",
                     "Safe concurrent access",
                     "Enforced integrity"],
         "minutes": 3, "visual": None,
         "speaker_notes": "Return to the agenda and tick each item."},
        {"layout": "practice", "heading": "Before next class, find a lost update",
         "bullets": ["Describe one from your own experience",
                     "One paragraph, bring it along"],
         "minutes": 2, "visual": None, "speaker_notes": None},
        {"layout": "next", "heading": "Next class formalises this as the relational model",
         "bullets": ["Relations, tuples, attributes", "Keys and constraints"],
         "minutes": 2, "visual": None, "speaker_notes": None},
    ],
}


def _document(course, planned, total, unit_title):
    """The teaching document for class 1, in the shape the renderer expects."""
    body = (
        "A flat file keeps one copy of the truth per file, and nothing stops a second "
        "copy from existing. Start from what students already do: a spreadsheet emailed "
        "around a team. Each recipient edits their own copy, and within a week there is "
        "no answer to the question 'what is the customer's address?' because there are "
        "four answers. That is not a performance problem, it is a correctness problem, "
        "and it is the reason databases exist."
    )
    mechanism = (
        "Concurrency is where file storage fails hardest. Two clerks open the same "
        "record, both read a balance of 1000, both subtract a 100 payment, and both "
        "write 900. One payment has vanished, and no error was raised anywhere. This is "
        "the lost update, and it is why a database offers transactions rather than just "
        "faster reads and writes. A transaction makes the read-modify-write sequence "
        "indivisible, so the second clerk either waits or is told to retry."
    )
    return {
        "title": "Why databases replaced flat files",
        "class_info": {
            "course": f"{course.name} ({course.code})",
            "unit": unit_title,
            "class_label": f"Class {planned.sequence} of {total}",
            "scheduled_on": planned.scheduled_on.isoformat()
            if planned.scheduled_on else None,
            "duration": f"{planned.duration_minutes} minutes",
            "topics": "Why databases replaced flat files",
            "level": "Computer Science, demonstration course",
            "syllabus_version": "v1",
            "objectives": list(planned.objectives or []),
            "kind": planned.kind,
        },
        "prerequisites": {
            "prior_knowledge": ["Reading and writing files in any language",
                                "What a spreadsheet is"],
            "recap_points": ["This is the first class; no recap is needed"],
            "recap_narrative": "Open with the shared-spreadsheet story instead of a "
                               "recap, since there is no previous class.",
        },
        "topics": [{
            "topic": "Why databases replaced flat files",
            "fundamentals": body,
            "terminology": [
                {"term": "Redundancy",
                 "definition": "The same fact stored in more than one place, so the "
                               "copies can disagree."},
                {"term": "Lost update",
                 "definition": "Two concurrent writes where the second silently "
                               "discards the first."},
            ],
            "how_it_works": mechanism,
            "steps": ["Both clerks read the balance",
                      "Both compute a new balance locally",
                      "Both write; the later write wins",
                      "One payment is gone with no error"],
            "illustration": "A timeline with two columns, Clerk A and Clerk B, showing "
                            "read 1000, read 1000, write 900, write 900.",
            "examples": [{
                "description": "Two payments against one balance",
                "walkthrough": "Starting balance 1000. Two payments of 100 are applied "
                               "concurrently. The correct result is 800. Because both "
                               "clerks read before either wrote, the stored result is "
                               "900 and one payment has disappeared.",
                "code": None, "output": None,
            }],
            "misconceptions": ["Thinking a database is simply a faster file",
                               "Assuming a single-user application cannot lose data"],
            "real_world": ["Seat booking", "Bank transfers", "Admission slot allocation"],
        }],
        "timing": [
            {"minutes": 5, "activity": "Open with the shared spreadsheet",
             "detail": "Ask who has emailed one around."},
            {"minutes": 20, "activity": "Three failures of file storage",
             "detail": "Redundancy, concurrency, integrity."},
            {"minutes": 20, "activity": "The lost update on the board",
             "detail": "Walk the two-clerk timeline."},
            {"minutes": 10, "activity": "Questions to the class", "detail": None},
            {"minutes": 5, "activity": "Summary and what comes next", "detail": None},
        ],
        "interaction": {
            "questions_to_ask": ["Where else would a lost update cause real harm?",
                                 "Is speed the reason to use a database?"],
            "discussion_prompts": ["When is a file genuinely good enough?"],
            "activities": [{
                "title": "Spot the lost update", "minutes": 8,
                "instructions": "In pairs, write a two-clerk timeline for a seat "
                                "booking and mark where the update is lost.",
            }],
            "likely_doubts": [{
                "doubt": "Could we not just save more often?",
                "response": "No. The problem is the gap between read and write, not "
                            "how often you write.",
            }],
        },
        "assessment": {
            "conceptual": [{
                "question": "Name three failures of flat-file storage.",
                "answer": "Redundancy and divergent copies, unsafe concurrent writes, "
                          "and no enforced integrity.",
            }],
            "application": [{
                "question": "Two clerks each apply a 100 payment to a balance of 1000 "
                            "concurrently. What is stored, and what should be?",
                "answer": "900 is stored; 800 is correct. One update was lost.",
            }],
            "mcqs": [{
                "question": "The main reason to prefer a database over files is:",
                "options": ["It is faster", "It guarantees correctness under "
                            "concurrency", "It uses less disk", "It is easier to code"],
                "answer": "b) It guarantees correctness under concurrency",
            }],
            "homework": {
                "task": "Describe, in one paragraph, a lost update you have seen or can "
                        "imagine in a system you use.",
                "guidance": "Name the two actors and the field they both wrote.",
            },
        },
        "summary": {
            "key_takeaways": ["Files allow copies of the truth to diverge",
                              "Concurrent writes lose data silently",
                              "Databases sell guarantees, not speed"],
            "definitions": [{"term": "Transaction",
                             "definition": "A sequence of operations applied as one "
                                           "indivisible unit."}],
            "formulas": [],
            "topics_completed": ["Why databases replaced flat files"],
            "next_class_preview": "Next class formalises all of this as the relational "
                                  "model: relations, tuples, attributes, and the keys "
                                  "that enforce integrity.",
        },
        "capacity_warning": None,
        "generation": {"model_calls": 0, "topics_requested": 1, "topics_explained": 1,
                       "seeded": True},
    }


def _embed(texts):
    """Embeddings for the seeded topics, or None if the model is unavailable."""
    try:
        from app.rag.embeddings import embed_documents

        return embed_documents(texts)
    except Exception as exc:  # the model is a large optional download
        print(f"  ! embeddings unavailable ({type(exc).__name__}); seeding topics "
              f"without them. Teacher workspace is unaffected; rebuild the course "
              f"index later for student search.")
        return None


def seed(db: Session) -> None:
    course = db.scalar(select(Course).where(Course.code == COURSE_CODE))
    if course is None:
        print(f"  ! {COURSE_CODE} not found. Run `python -m scripts.seed_demo` first.")
        return

    # The planner needs a timetable. Only filled where the course has none, so a
    # teacher's own settings are never overwritten.
    if not course.classes_per_week or not course.class_duration_minutes:
        course.start_date = course.start_date or date.today() + timedelta(days=7)
        course.end_date = course.end_date or (course.start_date + timedelta(weeks=14))
        course.classes_per_week = course.classes_per_week or 3
        course.class_duration_minutes = course.class_duration_minutes or 60
        course.semester = course.semester or f"{DEMO} Semester"
        print("  set the course timetable: 3 classes a week, 60 minutes")

    document = db.scalar(select(SyllabusDocument).where(
        SyllabusDocument.course_id == course.id, SyllabusDocument.is_active.is_(True)))
    if document is not None:
        print(f"  syllabus v{document.version} is already confirmed; leaving it alone")
    else:
        document = SyllabusDocument(
            course_id=course.id, original_filename=f"{DEMO.lower()}_syllabus.pdf",
            file_path=f"uploads/syllabi/{DEMO.lower()}-seeded.pdf", file_type="pdf",
            version=1, is_active=True, parsing_status="completed",
            confirmed_at=datetime.now(UTC), hierarchy=HIERARCHY,
            parsing_report={"pages_processed": 2, "units": 2, "topics": 4,
                            "subtopics": 1, "empty_pages": [], "ocr_pages": [],
                            "warnings": ["Seeded demonstration syllabus."],
                            "needs_review": False},
        )
        db.add(document)
        db.flush()

        rows, inputs = [], []
        for position, unit_node in enumerate(HIERARCHY["units"]):
            unit = SyllabusUnit(
                syllabus_document_id=document.id, unit_number=position + 1,
                title=unit_node["title"], number=unit_node["number"],
                position=position, pages=[], official_hours=unit_node["hours"],
            )
            db.add(unit)
            db.flush()

            def add(nodes, parent, path):
                for node in nodes:
                    context = (*path, node["title"])
                    topic = SyllabusTopic(
                        course_id=course.id, syllabus_document_id=document.id,
                        syllabus_unit_id=unit.id, parent=parent, title=node["title"],
                        description=node["description"], number=node["number"],
                        pages=[], position=len(rows),
                        official_hours=node["hours"],
                    )
                    rows.append(topic)
                    inputs.append(" > ".join(context))
                    add(node["subtopics"], topic, context)

            add(unit_node["topics"], None, (unit_node["title"],))

        vectors = _embed(inputs)
        if vectors:
            for topic, vector in zip(rows, vectors, strict=True):
                topic.embedding = vector
        db.add_all(rows)
        db.flush()
        print(f"  confirmed syllabus v1: 2 units, {len(rows)} topics, official hours "
              f"on both units")

    units = {unit.id: unit for unit in db.scalars(select(SyllabusUnit).where(
        SyllabusUnit.syllabus_document_id == document.id).order_by(
        SyllabusUnit.position))}
    topics = list(db.scalars(select(SyllabusTopic).where(
        SyllabusTopic.syllabus_document_id == document.id,
        SyllabusTopic.parent_id.is_(None)).order_by(SyllabusTopic.position)))

    plan = db.scalar(select(TeachingPlan).where(
        TeachingPlan.course_id == course.id, TeachingPlan.status == PLAN_APPROVED))
    if plan is not None:
        print(f"  teaching plan v{plan.version} is already approved; leaving it alone")
    else:
        plan = TeachingPlan(
            course_id=course.id, syllabus_document_id=document.id, version=1,
            status=PLAN_APPROVED, source="deterministic",
            approved_at=datetime.now(UTC),
            assumptions=[
                "Seeded demonstration plan. Unit hours come from the syllabus; the "
                "grouping was written by hand rather than proposed by a model.",
            ],
            basis={"prompt_version": "seed", "allocation": "seeded",
                   "official_hours_topics": 0, "estimated_hours_topics": len(topics),
                   "total_topics": len(topics), "slot_minutes": 60,
                   "classes_per_week": course.classes_per_week, "seeded": True},
        )
        db.add(plan)
        db.flush()

        # One class per top-level topic, then a revision class. Dated on the course
        # cadence so the schedule looks like a real term.
        cursor = course.start_date or date.today() + timedelta(days=7)
        for sequence, topic in enumerate(topics, 1):
            while cursor.weekday() > 4:
                cursor += timedelta(days=1)
            planned = PlannedClass(
                teaching_plan_id=plan.id, sequence=sequence, title=topic.title,
                kind=KIND_LECTURE, status=CLASS_PLANNED, scheduled_on=cursor,
                duration_minutes=course.class_duration_minutes or 60,
                objectives=[f"Explain {topic.title.lower()}",
                            "Apply it to a worked example"],
                teaching_notes=None,
            )
            db.add(planned)
            db.flush()
            db.add(PlannedClassTopic(
                planned_class_id=planned.id, syllabus_topic_id=topic.id,
                position=0, allocated_minutes=45, source="deterministic"))
            cursor += timedelta(days=2)

        while cursor.weekday() > 4:
            cursor += timedelta(days=1)
        revision = PlannedClass(
            teaching_plan_id=plan.id, sequence=len(topics) + 1,
            title="Revision: Units I and II", kind=KIND_REVISION,
            status=CLASS_PLANNED, scheduled_on=cursor,
            duration_minutes=course.class_duration_minutes or 60,
            objectives=["Consolidate both units before assessment"],
        )
        db.add(revision)
        db.flush()
        for position, topic in enumerate(topics):
            db.add(PlannedClassTopic(
                planned_class_id=revision.id, syllabus_topic_id=topic.id,
                position=position, source="deterministic"))
        print(f"  approved teaching plan v1: {len(topics) + 1} classes "
              f"({len(topics)} lectures and one revision)")

    classes = list(db.scalars(select(PlannedClass).where(
        PlannedClass.teaching_plan_id == plan.id).order_by(PlannedClass.sequence)))
    first = classes[0]
    total = len(classes)
    unit_title = units[topics[0].syllabus_unit_id].title if topics else "Unit I"

    MATERIAL_DIR.mkdir(parents=True, exist_ok=True)
    footer = f"{course.name} ({course.code}) - Class 1 of {total} - Audaxity"

    for kind, content, render in (
        ("teaching_pdf", _document(course, first, total, unit_title),
         lambda data, path: render_teaching_pdf(data, path, footer=footer)),
        ("ppt", DECK,
         lambda data, path: build_deck(DeckSpec.model_validate(data), path,
                                       footer=footer)),
    ):
        existing = db.scalar(select(ClassMaterial).where(
            ClassMaterial.planned_class_id == first.id, ClassMaterial.kind == kind))
        if existing is not None:
            print(f"  {kind} already exists on class 1; leaving it alone")
            continue
        # Validate before rendering, so the fixture is held to the same schema a
        # generated one is. A seed that bypasses validation proves nothing.
        if kind == "teaching_pdf":
            TeachingDocument.model_validate(content)
        material = ClassMaterial(
            planned_class_id=first.id, kind=kind, status=MATERIAL_READY,
            content=content, prompt_version="seed", provider="seeded",
            model="hand-written demonstration content",
            generated_at=datetime.now(UTC),
        )
        db.add(material)
        db.flush()
        suffix = "pdf" if kind == "teaching_pdf" else "pptx"
        path = render(content, MATERIAL_DIR / f"{material.id}.{suffix}")
        material.file_path = str(path)
        size = Path(path).stat().st_size
        print(f"  rendered {kind}: {Path(path).name} ({size:,} bytes)")


def main() -> None:
    print("Seeding the teacher workspace for the demo college course.")
    with Session(engine) as db:
        seed(db)
        db.commit()
    print()
    print("Done. Sign in as professor@demo-college.example and open /teach.")
    print("The password is DEMO_PASSWORD in scripts/seed_demo.py.")
    print("Class 1 has a teaching PDF and a deck you can download straight away;")
    print("the other classes have none, so you can try generating one yourself.")


if __name__ == "__main__":
    main()
