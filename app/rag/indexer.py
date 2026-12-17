import logging
import threading

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.models.lecture import Lecture
from app.models.note import Note
from app.models.rag_chunk import RAGChunk
from app.models.transcript import Transcript
from app.core.constants import NoteStatus

from app.rag.chunker import (
    INDEX_VERSION,
    build_note_chunks,
    build_transcript_chunks,
)
from app.rag.embeddings import embed_documents
from app.rag.retriever import _invalidate_bm25_cache

logger = logging.getLogger(__name__)


def index_course(
    db: Session,
    course_id,
) -> int:

    lectures = db.scalars(
        select(Lecture)
        .where(Lecture.course_id == course_id)
        .order_by(Lecture.created_at)
    ).all()

    if not lectures:
        return 0

    db.execute(
        delete(RAGChunk).where(
            RAGChunk.course_id == course_id
        )
    )

    db.flush()

    all_chunks = []

    for lecture in lectures:

        note = db.scalar(
            select(Note).where(
                Note.lecture_id == lecture.id
            )
        )

        # Course search is shared with students: never index unpublished material.
        if not note or note.status != NoteStatus.APPROVED:
            continue

        all_chunks.extend(
            build_note_chunks(
                note=note,
                lecture=lecture,
            )
        )

        transcript = db.scalar(
            select(Transcript).where(
                Transcript.lecture_id == lecture.id
            )
        )

        if transcript:
            all_chunks.extend(
                build_transcript_chunks(
                    transcript=transcript,
                    lecture=lecture,
                )
            )

    if not all_chunks:
        db.commit()
        return 0

    texts = [
        chunk["content"]
        for chunk in all_chunks
    ]

    embeddings = embed_documents(texts)

    if len(embeddings) != len(all_chunks):
        raise RuntimeError(
            "Embedding model returned a different number of vectors "
            "than input chunks."
        )

    if any(len(embedding) != 384 for embedding in embeddings):
        raise RuntimeError(
            "Embedding model must return 384-dimensional vectors."
        )

    for chunk, embedding in zip(
        all_chunks,
        embeddings,
    ):
        chunk["chunk_metadata"] = {**chunk.pop("metadata"), "index_version": INDEX_VERSION}
        db.add(
            RAGChunk(
                **chunk,
                embedding=embedding,
            )
        )

    db.commit()

    # Invalidate BM25 cache for this course
    _invalidate_bm25_cache(course_id)

    return len(all_chunks)


_index_locks: dict = {}
_index_locks_guard = threading.Lock()


def ensure_course_index(db: Session, course_id) -> None:
    """Index the course's published notes if the search index is missing or stale.

    Indexing used to happen only when a teacher pressed a button, so most courses
    had nothing to search. The tutor then rebuilt a stale index before answering,
    but the study companion and past-paper explanations did not, and told students
    "I could not find relevant material" about lectures they could see. Everything
    that searches a course now calls this first. The index is derived data:
    rebuilding it changes no record a person created.
    """
    approved = db.execute(
        select(Note.lecture_id, Note.updated_at)
        .join(Lecture, Lecture.id == Note.lecture_id)
        .where(Lecture.course_id == course_id, Note.status == NoteStatus.APPROVED)
    ).all()
    if not approved:
        return
    indexed = dict(db.execute(
        select(RAGChunk.lecture_id, func.min(RAGChunk.created_at))
        .where(RAGChunk.course_id == course_id)
        .group_by(RAGChunk.lecture_id)
    ).all())
    stale = any(
        lecture_id not in indexed
        or (updated_at is not None and indexed[lecture_id] is not None
            and updated_at > indexed[lecture_id])
        for lecture_id, updated_at in approved
    )
    if not stale:
        # Passages built by an older version of the chunker are stale too.
        first = db.scalar(select(RAGChunk.chunk_metadata)
                          .where(RAGChunk.course_id == course_id).limit(1))
        stale = not isinstance(first, dict) or first.get("index_version") != INDEX_VERSION
    if not stale:
        return
    with _index_locks_guard:
        lock = _index_locks.setdefault(course_id, threading.Lock())
    with lock:
        try:
            count = index_course(db, course_id)
            logger.info("Indexed course %s (%s passages)", course_id, count)
        except Exception as exc:
            db.rollback()
            logger.warning("Could not index course %s (%s)", course_id, type(exc).__name__)
