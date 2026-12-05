"""Seed four recorded lectures into the coaching demo course (DEMO-COA-PHY).

The lectures, their approved notes and their syllabus coverage were produced once by
the real teacher pipeline and exported to scripts/demo_lectures/ (see
export_demo_lectures.py). This script recreates them without calling any AI model.

It is safe to run any number of times:

* A lecture whose title already exists in the course is not created again.
* A seeded lecture is linked to the planned class with the same sequence number once
  the course has an approved teaching plan, provided that class has no lecture yet.
  The class is then marked completed.
* Syllabus coverage is filled in once the course syllabus has topics with the same
  titles, and only for lectures that have no coverage rows yet.

So on a fresh database you can run it straight after seed_demo.py (which calls it),
then, after the teacher has uploaded the syllabus and approved a teaching plan, run it
again to link the classes and fill in the coverage.

Nothing existing is deleted or overwritten.

Run:  uv run python scripts/seed_demo_lectures.py
"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app.models  # noqa: E402,F401  (registers every mapper)
from app.core.constants import LectureSourceType, LectureStatus, NoteStatus  # noqa: E402
from app.database.database import engine  # noqa: E402
from app.models.course import Course  # noqa: E402
from app.models.lecture import Lecture  # noqa: E402
from app.models.note import Note  # noqa: E402
from app.models.syllabus import SyllabusTopic  # noqa: E402
from app.models.syllabus_mapping import SyllabusMapping  # noqa: E402
from app.models.teaching_plan import (  # noqa: E402
    CLASS_COMPLETED, PLAN_APPROVED, PlannedClass, TeachingPlan,
)
from app.models.transcript import Transcript  # noqa: E402

COURSE_CODE = "DEMO-COA-PHY"
FIXTURES = Path(__file__).resolve().parent / "demo_lectures"
OUTPUT_DIR = Path(__file__).resolve().parents[1] / "outputs"
NO_SYLLABUS = "Seeded before the syllabus existed. Retry from the lecture."


def load_fixtures() -> list[dict]:
    return [json.loads(path.read_text(encoding="utf-8"))
            for path in sorted(FIXTURES.glob("class_*.json"))]


def export_files(notes: dict, sequence: int) -> tuple[str | None, str | None]:
    """Render the PDF and HTML copies locally. Optional: the app reads notes from the
    database, so a failure here only means there is no download file yet."""
    try:
        from app.ai.export.html_renderer import render_html
        from app.ai.export.pdf_generator import generate_pdf

        OUTPUT_DIR.mkdir(exist_ok=True)
        stem = OUTPUT_DIR / f"demo_class_{sequence:02d}_notes"
        pdf, html = f"{stem}.pdf", f"{stem}.html"
        generate_pdf(notes, pdf)
        render_html(notes, html)
        return pdf, html
    except Exception as exc:  # noqa: BLE001
        print(f"  could not render note files for class {sequence}: {exc}")
        return None, None


def approved_classes(db: Session, course: Course) -> dict[int, PlannedClass]:
    plan = db.scalar(select(TeachingPlan).where(
        TeachingPlan.course_id == course.id, TeachingPlan.status == PLAN_APPROVED))
    if plan is None:
        return {}
    return {c.sequence: c for c in db.scalars(
        select(PlannedClass).where(PlannedClass.teaching_plan_id == plan.id))}


def topics_by_title(db: Session, course: Course) -> dict[str, list[SyllabusTopic]]:
    """Topics grouped by title, in syllabus order. A syllabus can use one title in
    two units (for example "Replication"), so a title maps to a list."""
    topics: dict[str, list[SyllabusTopic]] = {}
    for topic in db.scalars(select(SyllabusTopic)
                            .where(SyllabusTopic.course_id == course.id)
                            .order_by(SyllabusTopic.position, SyllabusTopic.created_at)):
        topics.setdefault(topic.title.strip().lower(), []).append(topic)
    return topics


def create_lecture(db: Session, course: Course, data: dict) -> Lecture:
    pdf, html = export_files(data["note_content"], data["class_sequence"])
    lecture = Lecture(
        course_id=course.id,
        title=data["lecture_title"],
        source_type=LectureSourceType.TRANSCRIPT,
        status=LectureStatus.COMPLETED,
        pdf_path=pdf,
        html_path=html,
    )
    db.add(lecture)
    db.flush()
    db.add(Transcript(lecture_id=lecture.id, content=data["transcript"]))
    db.add(Note(
        lecture_id=lecture.id,
        title=data["note_title"],
        content=data["note_content"],
        pdf_path=pdf,
        html_path=html,
        status=NoteStatus.APPROVED,
    ))
    db.flush()
    return lecture


def link_class(db: Session, lecture: Lecture, planned: PlannedClass | None) -> bool:
    if lecture.planned_class_id is not None or planned is None:
        return False
    taken = db.scalar(select(func.count()).select_from(Lecture)
                      .where(Lecture.planned_class_id == planned.id))
    if taken:
        return False
    lecture.planned_class_id = planned.id
    if planned.status != CLASS_COMPLETED:
        planned.status = CLASS_COMPLETED
        planned.completed_at = planned.completed_at or datetime.now(timezone.utc)
    return True


def fill_coverage(db: Session, lecture: Lecture, data: dict,
                  topics: dict[str, list[SyllabusTopic]]) -> int:
    existing = db.scalar(select(func.count()).select_from(SyllabusMapping)
                         .where(SyllabusMapping.lecture_id == lecture.id))
    if existing:
        return 0
    added = 0
    seen: dict[str, int] = {}
    # The fixture lists mappings in syllabus order, so the second "Replication" row
    # belongs to the second topic called "Replication".
    for row in data["syllabus_mappings"]:
        key = row["topic_title"].strip().lower()
        index = seen.get(key, 0)
        seen[key] = index + 1
        candidates = topics.get(key, [])
        if index >= len(candidates):
            continue
        topic = candidates[index]
        db.add(SyllabusMapping(
            lecture_id=lecture.id,
            syllabus_topic_id=topic.id,
            status=row["status"],
            confidence=row["confidence"],
            explanation=row["explanation"],
            needs_review=row["needs_review"],
            evidence=row["evidence"],
        ))
        added += 1
    if added:
        lecture.alignment_status = "completed"
        lecture.alignment_error = None
    elif lecture.alignment_status is None:
        # No syllabus yet. "failed" is the state that offers the teacher a retry.
        lecture.alignment_status = "failed"
        lecture.alignment_error = NO_SYLLABUS
    return added


def seed_lectures(db: Session, course: Course | None = None) -> list[str]:
    """Create or complete the demo lectures. Returns one line per lecture."""
    course = course or db.scalar(select(Course).where(Course.code == COURSE_CODE))
    if course is None:
        return [f"Course {COURSE_CODE} not found; run seed_demo.py first."]
    classes = approved_classes(db, course)
    topics = topics_by_title(db, course)
    report = []
    for data in load_fixtures():
        sequence = data["class_sequence"]
        lecture = db.scalar(select(Lecture).where(
            Lecture.course_id == course.id, Lecture.title == data["lecture_title"]))
        created = lecture is None
        if created:
            lecture = create_lecture(db, course, data)
        linked = link_class(db, lecture, classes.get(sequence))
        mapped = fill_coverage(db, lecture, data, topics)
        db.flush()
        parts = ["created" if created else "already present"]
        if linked:
            parts.append(f"linked to class {sequence}")
        if mapped:
            parts.append(f"{mapped} coverage rows")
        report.append(f"  Class {sequence}: {data['lecture_title']} ({', '.join(parts)})")
    return report


def main() -> None:
    with Session(engine) as db:
        lines = seed_lectures(db)
        db.commit()
    print("Demo lectures:")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
