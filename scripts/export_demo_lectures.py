"""Export demo lectures from the local database into scripts/demo_lectures/.

Used once to capture lectures recorded through the real teacher pipeline, so that
`seed_demo_lectures.py` can recreate them on a fresh database without calling any
AI model. Run:  uv run python scripts/export_demo_lectures.py
"""
import json
import sys
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.database.database import engine  # noqa: E402
from app.models.course import Course  # noqa: E402
from app.models.lecture import Lecture  # noqa: E402
from app.models.note import Note  # noqa: E402
from app.models.syllabus import SyllabusTopic  # noqa: E402
from app.models.syllabus_mapping import SyllabusMapping  # noqa: E402
from app.models.teaching_plan import PlannedClass  # noqa: E402
from app.models.transcript import Transcript  # noqa: E402

COURSE_CODE = "DEMO-COA-PHY"
OUT = Path(__file__).resolve().parent / "demo_lectures"
# Lectures 2-5 of the demo course; lecture 1 was a hand-made test and is not exported.
SEQUENCES = {2, 3, 4, 5}

with Session(engine) as db:
    course = db.scalar(select(Course).where(Course.code == COURSE_CODE))
    rows = db.execute(
        select(Lecture, PlannedClass)
        .join(PlannedClass, Lecture.planned_class_id == PlannedClass.id)
        .where(Lecture.course_id == course.id, PlannedClass.sequence.in_(SEQUENCES))
        .order_by(PlannedClass.sequence)
    ).all()
    for lecture, planned in rows:
        transcript = db.scalar(select(Transcript).where(Transcript.lecture_id == lecture.id))
        note = db.scalar(select(Note).where(Note.lecture_id == lecture.id))
        mappings = db.execute(
            select(SyllabusMapping, SyllabusTopic)
            .join(SyllabusTopic, SyllabusMapping.syllabus_topic_id == SyllabusTopic.id)
            .where(SyllabusMapping.lecture_id == lecture.id)
            # Syllabus order, so a title used by two topics can be matched by position.
            .order_by(SyllabusTopic.position, SyllabusTopic.created_at)
        ).all()
        data = {
            "class_sequence": planned.sequence,
            "class_title": planned.title,
            "lecture_title": lecture.title,
            "transcript": transcript.content,
            "note_title": note.title,
            "note_content": note.content,
            "syllabus_mappings": [
                {"topic_title": topic.title, "status": m.status, "confidence": m.confidence,
                 "explanation": m.explanation, "needs_review": m.needs_review,
                 "evidence": m.evidence}
                for m, topic in mappings
            ],
        }
        path = OUT / f"class_{planned.sequence:02d}.json"
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"{path.name}: {note.title[:60]} · {len(data['syllabus_mappings'])} syllabus mappings")
