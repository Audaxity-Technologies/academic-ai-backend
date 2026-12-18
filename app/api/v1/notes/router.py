from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.database.dependencies.database import get_db
from app.database.dependencies.auth import get_current_user
from app.models.user import User
from app.schemas.note import CourseNoteResponse, NoteResponse, NoteUpdate
from app.services.note_service import NoteService
from app.services.storage import get_storage, lecture_key
from app.services.stored_files import serve_stored_file
from app.services.course_service import CourseService
from app.services.material_access import authorize_note
from app.core.constants import UserRole, NoteStatus
from fastapi.responses import FileResponse
import tempfile
from pathlib import Path
from typing import Literal
from sqlalchemy import delete, select
from app.models.lecture import Lecture
from app.models.teaching_plan import PlannedClass
from app.models.rag_chunk import RAGChunk
from app.ai.export.pdf_generator import generate_pdf
from app.ai.export.html_renderer import render_html


router = APIRouter(
    prefix="/notes",
    tags=["Notes"],
)


@router.get(
    "/",
    response_model=list[NoteResponse],
)
def get_notes(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    note_service = NoteService(db)

    courses = CourseService(db).list_courses(current_user)
    return [note for course in courses for note in note_service.get_course_notes(course.id)
            if current_user.role == UserRole.TEACHER or note.status == NoteStatus.APPROVED]


@router.get(
    "/{note_id}",
    response_model=NoteResponse,
)
def get_note(
    note_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    note_service = NoteService(db)

    note = note_service.get_note(note_id)

    if note is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Note not found",
        )

    return authorize_note(db, current_user, note)


@router.get(
    "/lecture/{lecture_id}",
    response_model=NoteResponse,
)
def get_lecture_note(
    lecture_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    note_service = NoteService(db)

    note = note_service.get_lecture_note(lecture_id)

    if note is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Note not found for this lecture",
        )

    return authorize_note(db, current_user, note)


@router.get(
    "/course/{course_id}",
    response_model=list[CourseNoteResponse],
)
def get_course_notes(
    course_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    note_service = NoteService(db)

    CourseService(db).get_course_for_user(course_id, current_user)
    notes = [note for note in note_service.get_course_notes(course_id)
             if current_user.role == UserRole.TEACHER or note.status == NoteStatus.APPROVED]

    # Each note's lecture, and the planned class it was delivered for, so the
    # student page can list notes lecture by lecture. Two queries, not one per note.
    lectures = {
        lecture.id: lecture
        for lecture in db.scalars(
            select(Lecture).where(Lecture.id.in_([note.lecture_id for note in notes]))
        )
    } if notes else {}
    class_ids = {l.planned_class_id for l in lectures.values() if l.planned_class_id}
    classes = {
        planned.id: planned
        for planned in db.scalars(
            select(PlannedClass).where(PlannedClass.id.in_(class_ids))
        )
    } if class_ids else {}

    listed = []
    for note in notes:
        lecture = lectures.get(note.lecture_id)
        planned = classes.get(lecture.planned_class_id) if lecture and lecture.planned_class_id else None
        item = CourseNoteResponse.model_validate(note).model_copy(update={
            "lecture_title": lecture.title if lecture else None,
            "lecture_recorded_at": lecture.created_at if lecture else None,
            "class_sequence": planned.sequence if planned else None,
            "class_title": planned.title if planned else None,
            "class_date": planned.scheduled_on if planned else None,
        })
        listed.append(item)
    return listed


@router.put(
    "/{note_id}",
    response_model=NoteResponse,
)
def update_note(
    note_id: UUID,
    request: NoteUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    note_service = NoteService(db)

    note = note_service.get_note(note_id)

    if note is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Note not found",
        )

    authorize_note(db, current_user, note, write=True)
    changed = request.title is not None or request.content is not None
    content = request.content.model_dump() if request.content is not None else dict(note.content)
    if request.title is not None:
        content["title"] = request.title
    if changed:
        # Generate a matching revision before committing new note content. The files
        # are made in a temporary directory and then stored, so this works the same on
        # a machine whose own disk does not survive the next deploy.
        revision = f"{note.id}_{uuid4().hex}"
        with tempfile.TemporaryDirectory() as workspace:
            pdf_file = Path(workspace) / f"{revision}.pdf"
            html_file = Path(workspace) / f"{revision}.html"
            generate_pdf(content, str(pdf_file))
            render_html(content, str(html_file))
            lecture = note.lecture
            # The institution only shapes the key's prefix, so a lecture whose course
            # is not loaded still gets a valid, course-scoped key.
            institution = getattr(getattr(lecture, "course", None), "institution_id", None)
            lecture_id = getattr(lecture, "id", None) or note.lecture_id
            pdf_key = lecture_key(institution, lecture.course_id, lecture_id,
                                  f"{revision}.pdf")
            html_key = lecture_key(institution, lecture.course_id, lecture_id,
                                   f"{revision}.html")
            storage = get_storage()
            storage.put(pdf_key, pdf_file, content_type="application/pdf")
            storage.put(html_key, html_file, content_type="text/html")
        note.pdf_path, note.html_path = pdf_key, html_key
        note.lecture.pdf_path, note.lecture.html_path = pdf_key, html_key
    updated_note = note_service.update_note(
        note=note,
        title=request.title,
        content=content if changed else None,
        status=NoteStatus.DRAFT if changed else request.status,
    )

    # Old embeddings must not expose withdrawn or edited course material.
    db.execute(delete(RAGChunk).where(RAGChunk.course_id == note.lecture.course_id))

    db.commit()
    db.refresh(updated_note)

    return updated_note


@router.get("/{note_id}/download/{file_type}")
def download_note(
    note_id: UUID,
    file_type: Literal["pdf"],
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    note = authorize_note(db, current_user, NoteService(db).get_note(note_id))
    if not note.pdf_path:
        raise HTTPException(status_code=404, detail="PDF is not available for this note")
    # Authorised above. On an object store the browser is redirected to a short-lived
    # signed link, so the PDF never travels through the API process.
    return serve_stored_file(note.pdf_path, filename=f"lecture-{note.id}.pdf",
                             media_type="application/pdf",
                             missing="PDF file not found")
