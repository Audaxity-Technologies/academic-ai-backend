from uuid import UUID

from sqlalchemy.orm import Session

from app.core.constants import LectureSourceType, LectureStatus, NoteStatus
from app.models.lecture import Lecture
from app.models.note import Note
from app.models.transcript import Transcript
from app.repositories.lecture_repository import LectureRepository
from app.repositories.note_repository import NoteRepository
from app.repositories.transcript_repository import TranscriptRepository

APPROVED_NOTE_KEPT = (
    "These notes have already been approved, so they were not replaced. "
    "Move them back to draft first if you want them made again."
)


class LectureService:
    def __init__(self, db: Session):
        self.db = db
        self.lecture_repository = LectureRepository(db)
        self.transcript_repository = TranscriptRepository(db)
        self.note_repository = NoteRepository(db)

    def create_lecture(
        self,
        course_id: UUID,
        title: str,
        source_type: LectureSourceType,
        source_path: str | None = None,
        planned_class_id: UUID | None = None,
    ) -> Lecture:

        lecture = Lecture(
            course_id=course_id,
            title=title,
            source_type=source_type,
            source_path=source_path,
            status=LectureStatus.PROCESSING,
            # Set when the teacher recorded from a planned class, so the delivery
            # comparison has something to compare against. Callers that know nothing
            # about plans keep working unchanged.
            planned_class_id=planned_class_id,
        )

        return self.lecture_repository.create(lecture)

    def save_transcript(
        self,
        lecture: Lecture,
        content: str,
        language: str | None = None,
        transcript_path: str | None = None,
        segments: list | None = None,
    ) -> Transcript:

        if transcript_path:
            lecture.transcript_path = transcript_path

        # A lecture has one transcript. One kept from a run that found nothing to
        # teach is replaced when the recording is tried again.
        existing = self.transcript_repository.get_by_lecture(lecture.id)
        if existing is not None:
            existing.content = content
            existing.language = language
            existing.segments = segments
            return self.transcript_repository.update(existing)

        transcript = Transcript(
            lecture_id=lecture.id,
            content=content,
            language=language,
            segments=segments,
        )

        self.transcript_repository.create(transcript)

        return transcript

    def save_note(
        self,
        lecture: Lecture,
        title: str,
        content: dict,
        pdf_path: str | None = None,
        html_path: str | None = None,
    ) -> Note:
        """Save the lecture's note, replacing a draft that is already there.

        A lecture has one note. Regenerating used to insert a second row, and
        `get_by_lecture` has no ordering, so which of the two the teacher saw was
        decided by the database. An approved note is never replaced here: approval
        is the teacher's signature, and students read from it.
        """
        existing = self.note_repository.get_by_lecture(lecture.id)
        if existing is not None and existing.status == NoteStatus.APPROVED:
            raise ValueError(APPROVED_NOTE_KEPT)

        if existing is not None:
            existing.title = title
            existing.content = content
            existing.pdf_path = pdf_path
            existing.html_path = html_path
            existing.status = NoteStatus.DRAFT
            note = existing
        else:
            note = Note(
                lecture_id=lecture.id,
                title=title,
                content=content,
                pdf_path=pdf_path,
                html_path=html_path,
                status=NoteStatus.DRAFT,
            )
            self.note_repository.create(note)

        lecture.pdf_path = pdf_path
        lecture.html_path = html_path

        return note

    def mark_completed(self, lecture: Lecture) -> Lecture:
        lecture.status = LectureStatus.COMPLETED
        return self.lecture_repository.update(lecture)

    def mark_failed(self, lecture: Lecture) -> Lecture:
        lecture.status = LectureStatus.FAILED
        return self.lecture_repository.update(lecture)

    def get_lecture(self, lecture_id: UUID) -> Lecture | None:
        return self.lecture_repository.get_by_id(lecture_id)

    def get_course_lectures(self, course_id: UUID) -> list[Lecture]:
        return self.lecture_repository.get_by_course(course_id)
