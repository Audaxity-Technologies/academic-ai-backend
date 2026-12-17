import logging
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.ai.llm.llm_client import ProvidersUnavailable
from app.ai.syllabus.compact_lists import expand_compact_lists
from app.ai.syllabus.structurer import inspect_hierarchy, parse_syllabus
from app.core.config import settings
from app.models.course import Course
from app.models.syllabus import SyllabusTopic
from app.models.syllabus_document import SyllabusDocument
from app.models.syllabus_unit import SyllabusUnit
from app.rag.embeddings import embed_documents
from app.services.storage import course_key, get_storage
from app.services.stored_files import file_for_processing
from app.schemas.syllabus_document import SyllabusHierarchy
from app.services.syllabus_continuity_service import link_versions

logger = logging.getLogger(__name__)


PARSING_STAGES = {"extracting", "structuring", "validating"}


def embedding_inputs(hierarchy) -> list[str]:
    """The text embedded for each topic, in the order the topic rows are created.

    A pure function of the hierarchy, deliberately: it lets `confirm` compute the
    embeddings before it takes any database lock, and it doubles as the fingerprint
    that proves the draft did not change in between. The traversal must stay identical
    to the one in `confirm`, which is why both are depth-first over units then topics
    then subtopics.
    """
    inputs: list[str] = []

    def walk(nodes, path):
        for node in nodes:
            context = (*path, node.title)
            inputs.append(" > ".join(context) + (
                f"\n{node.description}" if node.description else ""
            ) + (
                "\nSubtopics: " + ", ".join(child.title for child in node.subtopics)
                if node.subtopics else ""
            ))
            walk(node.subtopics, context)

    for unit in hierarchy.units:
        walk(unit.topics, (unit.title,))
    return inputs


def parse_failure_message(exc: Exception) -> str:
    """What the teacher reads when extraction fails: the cause and the next step.

    It used to say "Check the server log", which no teacher can do.
    """
    if type(exc) is ValueError:
        return str(exc)[:500]
    if isinstance(exc, ProvidersUnavailable):
        return ("The topics could not be extracted because the AI service is over its "
                "usage limit or not responding. Your file is saved; choose Try again "
                "in a few minutes.")
    return ("The topics could not be extracted from this file. Try again; if it keeps "
            "failing, upload the syllabus as a Word (.docx) or plain-text file.")


class DocumentConflict(ValueError):
    pass


# Words that appear in course titles without saying what the subject is.
_TITLE_NOISE = frozenset({
    "and", "of", "the", "to", "in", "for", "with", "introduction", "course", "theory",
    "lab", "laboratory", "demo", "advanced", "basic", "basics", "fundamentals",
    "principles", "i", "ii", "iii", "iv", "unit", "semester", "class", "engineering",
})


def _subject_words(text: str | None) -> set[str]:
    return {word for word in re.findall(r"[a-z]+", (text or "").lower())
            if word not in _TITLE_NOISE}


def _abbreviates(short: str, full: str) -> bool:
    """Whether a word in capitals ("DBMS", "OS") could stand for the other title.

    Its letters must appear in order, from the first letter of the title. Loose on
    purpose: a missed warning costs less than a wrong one.
    """
    letters = re.sub(r"[^a-z]", "", full.lower())
    for word in re.findall(r"\b[A-Z]{2,6}\b", short):
        remaining = iter(letters)
        if letters[:1] == word[0].lower() and all(c in remaining for c in word.lower()):
            return True
    return False


def subject_mismatch(hierarchy, course) -> str | None:
    """A warning when the syllabus appears to be for a different course.

    An Operating Systems syllabus was once confirmed on a Physics course: coverage
    fell to 0% and the institution was told the course was 96% behind. This warns and
    does not refuse, because names legitimately differ ("DBMS", "Database Systems").
    It stays silent when there is nothing to compare, when the course code matches,
    or when the titles share a word or one could abbreviate the other.
    """
    subject, name = getattr(hierarchy, "subject_name", None), getattr(course, "name", None)
    if not subject or not name:
        return None
    squash = lambda text: re.sub(r"[^a-z0-9]", "", (text or "").lower())  # noqa: E731
    code = squash(getattr(hierarchy, "course_code", None))
    if code and code == squash(getattr(course, "code", None)):
        return None
    theirs, ours = _subject_words(subject), _subject_words(name)
    if not theirs or not ours or theirs & ours:
        return None
    if _abbreviates(name, subject) or _abbreviates(subject, name):
        return None
    return (f"This looks like the syllabus for \u201c{subject}\u201d, and this course is "
            f"\u201c{name}\u201d. Check you uploaded the right document: coverage and the "
            "teaching plan will follow it.")


class SyllabusDocumentService:
    def __init__(self, db: Session):
        self.db = db

    def upload_document(self, course_id: UUID, path: Path, filename: str):
        self.db.scalar(select(Course.id).where(Course.id == course_id).with_for_update())
        version = self.db.scalar(select(func.max(SyllabusDocument.version)).where(
            SyllabusDocument.course_id == course_id
        ))
        # The document reaches the store before the row exists, under a key scoped to
        # its institution and course. `file_path` holds that key; it used to hold a
        # filesystem path, and rows written then are still read correctly.
        course = self.db.get(Course, course_id)
        suffix = path.suffix.lower()
        key = course_key(getattr(course, "institution_id", None), course_id, "syllabi",
                         f"{uuid4().hex}{suffix}")
        get_storage().put(key, path)
        document = SyllabusDocument(
            course_id=course_id, file_path=key, original_filename=filename,
            file_type=suffix[1:], version=(version or 0) + 1, is_active=False,
        )
        self.db.add(document)
        try:
            self.db.commit()
        except Exception:
            get_storage().delete(key)
            raise
        return document

    def lock_document(self, document):
        self.db.refresh(document, with_for_update=True)
        if document.confirmed_at is not None:
            raise DocumentConflict("Confirmed versions are immutable. Upload a new version to make changes.")

    def parse(self, document):
        self.lock_document(document)
        if document.parsing_status == "completed" and document.hierarchy is not None:
            return
        if (document.parsing_status in PARSING_STAGES
                and document.updated_at > datetime.now(UTC) - timedelta(minutes=15)):
            raise DocumentConflict("This document is already being parsed.")
        attempt = uuid4()
        stored = document.file_path
        document.parsing_attempt = attempt
        document.parsing_status = "extracting"
        document.parsing_error = None
        self.db.commit()

        def lock_attempt():
            self.lock_document(document)
            if document.parsing_attempt != attempt:
                raise DocumentConflict("A newer parsing attempt replaced this one.")

        def publish_stage(stage):
            lock_attempt()
            document.parsing_status = stage
            self.db.commit()

        # Native extraction applies to PDFs only: `parse_document` rejects the flag for
        # any other format, and DOCX has no path but Docling anyway. Deciding here,
        # before any work starts, is deliberate — Docling holds a module-level lock for
        # the whole conversion, so abandoning a slow run on a timeout would leave that
        # lock held and block every later parse in the process.
        native_pdf = (
            settings.SYLLABUS_PDF_EXTRACTION == "native"
            and (document.file_type or "").lower() == "pdf"
        )
        try:
            # Parsing happens in a later request than the upload, so on an object store
            # the document has to come back to this machine first. On the local backend
            # this hands over the file where it already is, without copying it.
            with file_for_processing(stored, suffix=f".{document.file_type or 'pdf'}") as path:
                hierarchy, report, _ = parse_syllabus(
                    path, on_stage=publish_stage, native_pdf=native_pdf
                )
            lock_attempt()
            course = self.db.get(Course, document.course_id)
            mismatch = subject_mismatch(hierarchy, course)
            if mismatch:
                report.warnings.insert(0, mismatch)
                report.needs_review = True
            document.hierarchy = hierarchy.model_dump(mode="json")
            document.parsing_report = report.model_dump(mode="json")
            document.parsing_status = "completed"
            document.parsing_attempt = None
            document.parsed_at = func.now()
            self.db.commit()
        except Exception as exc:
            logger.exception("Syllabus parsing failed for %s", document.id)
            self.db.rollback()
            self.db.refresh(document, with_for_update=True)
            if document.parsing_attempt == attempt:
                document.parsing_status = "failed"
                document.parsing_attempt = None
                document.parsing_error = parse_failure_message(exc)
                self.db.commit()
            raise

    def split_again(self, document):
        """A new draft of a confirmed syllabus, with its run-on modules split.

        Syllabuses confirmed before `compact_lists` existed can hold one topic called
        "Content" per module. A confirmed version is immutable, because lectures are
        aligned to its topics, so this does not touch it: it copies the hierarchy into
        the next version, splits that, and leaves the teacher to review and confirm it
        as they would an upload. No model is called.
        """
        if document.confirmed_at is None or document.hierarchy is None:
            raise ValueError("Only a confirmed syllabus can be split again.")
        hierarchy = SyllabusHierarchy.model_validate(document.hierarchy)
        expanded, created = expand_compact_lists(hierarchy)
        if not expanded:
            raise ValueError("Every module already lists its topics separately.")
        self.db.scalar(select(Course.id).where(
            Course.id == document.course_id).with_for_update())
        version = self.db.scalar(select(func.max(SyllabusDocument.version)).where(
            SyllabusDocument.course_id == document.course_id)) or 0
        old = document.parsing_report or {}
        _, topics, subtopics = inspect_hierarchy(hierarchy, old.get("pages_processed", 1))
        draft = SyllabusDocument(
            course_id=document.course_id, file_path=document.file_path,
            original_filename=document.original_filename, file_type=document.file_type,
            version=version + 1, is_active=False, parsing_status="completed",
            parsed_at=func.now(), hierarchy=hierarchy.model_dump(mode="json"),
            parsing_report={
                **old, "units": len(hierarchy.units), "topics": topics,
                "subtopics": subtopics, "needs_review": True,
                "warnings": [f"{expanded} modules were split into {created} topics from "
                             "the syllabus's own wording. Check that each topic reads "
                             "as something you teach."],
            })
        self.db.add(draft)
        self.db.commit()
        self.db.refresh(draft)
        return draft

    def save_draft(self, document, hierarchy):
        self.lock_document(document)
        if document.parsing_status != "completed":
            raise ValueError("Parse the syllabus before editing it.")
        report = document.parsing_report
        warnings, topics, subtopics = inspect_hierarchy(hierarchy, report["pages_processed"])
        document.hierarchy = hierarchy.model_dump(mode="json")
        document.parsing_report = {
            **report,
            "units": len(hierarchy.units), "topics": topics, "subtopics": subtopics,
            "warnings": list(dict.fromkeys([*report["warnings"], *warnings])),
            "needs_review": bool(report["needs_review"] or warnings or hierarchy.needs_review),
        }
        self.db.commit()

    def checked_hierarchy(self, document) -> SyllabusHierarchy:
        """The draft, validated and ready to confirm. Raises if it is not."""
        if document.parsing_status != "completed" or document.hierarchy is None:
            raise ValueError("Parse and review the syllabus before confirming it.")
        hierarchy = SyllabusHierarchy.model_validate(document.hierarchy)
        _, topics, _ = inspect_hierarchy(hierarchy, document.parsing_report["pages_processed"])
        if not topics:
            raise ValueError(
                "This syllabus has no topics to teach against. Review the "
                "draft and add them, or upload a different document.")
        # A unit with no topics is allowed, because real syllabi have them.
        # BCSE204L's module 8 is "Contemporary Issues, 2 hours" with nothing
        # listed under it — a guest-lecture slot, printed exactly that way. The
        # parser read it correctly and then the confirmation refused it, so a
        # teacher uploading their own official document was stopped and had to
        # invent a topic for a module that deliberately has none.
        #
        # A module with no topics simply has no topics to cover: coverage
        # counts the topics that exist, and this one contributes none. That is
        # the honest reading, and it is what the syllabus says.
        return hierarchy

    def confirm(self, document):
        """Activate a reviewed draft: create its units and topics, and embed them.

        Embeddings are computed BEFORE the course row is locked, which is the whole
        shape of this method.

        Generating them is a machine-learning call: on a cold host it downloads the
        model, and even warm it is seconds of CPU for a large syllabus. It used to run
        between `SELECT ... FOR UPDATE` on the course and the final `COMMIT`, so that
        work happened while holding a row lock. An HTTP client giving up does not
        cancel the server thread, so one slow confirm left a transaction open with the
        course row locked — observed here as a backend `idle in transaction` for 21
        minutes, with every later confirm blocked behind it on `transactionid`. The
        course was effectively frozen until the process was restarted.

        Embedding inputs depend only on the stored hierarchy, never on database state,
        so they can be computed before any lock is taken. The hierarchy is fingerprinted
        before and after locking: if the draft was edited in between, the precomputed
        vectors no longer line up with the rows about to be written, and the caller is
        told to confirm again rather than being given mismatched embeddings.
        """
        if document.is_active and document.confirmed_at:
            return

        # --- outside the lock: validate, then do the slow machine-learning work ---
        hierarchy = self.checked_hierarchy(document)
        inputs = embedding_inputs(hierarchy)
        fingerprint = inputs
        vectors = embed_documents(inputs)
        if len(vectors) != len(inputs):
            raise DocumentConflict(
                "The embedding model returned the wrong number of vectors. Retry confirmation."
            )

        # --- now take the locks and write, with no model work in between ---
        self.db.scalar(select(Course.id).where(Course.id == document.course_id).with_for_update())
        self.db.refresh(document, with_for_update=True)
        if document.is_active and document.confirmed_at:
            return
        self.lock_document(document)
        hierarchy = self.checked_hierarchy(document)
        if embedding_inputs(hierarchy) != fingerprint:
            raise DocumentConflict(
                "This draft changed while it was being prepared. Confirm it again."
            )

        legacy_unit = self.db.scalar(select(SyllabusUnit.id).where(
            SyllabusUnit.syllabus_document_id == document.id
        ).limit(1))
        if legacy_unit is not None:
            raise DocumentConflict("This draft has legacy hierarchy rows. Upload a new version to preserve them.")
        topic_rows = []

        def add_topics(nodes, unit, parent, path):
            for node in nodes:
                context = (*path, node.title)
                # `embedding_inputs` walks the hierarchy in exactly this order, so the
                # row's position is also its index into the precomputed vectors.
                index = len(topic_rows)
                topic = SyllabusTopic(
                    course_id=document.course_id, syllabus_document_id=document.id,
                    syllabus_unit_id=unit.id, parent=parent, title=node.title,
                    description=node.description, number=node.number, pages=node.pages,
                    position=index, official_hours=node.hours, embedding=vectors[index],
                )
                topic_rows.append(topic)
                add_topics(node.subtopics, unit, topic, context)

        for position, node in enumerate(hierarchy.units):
            unit = SyllabusUnit(
                syllabus_document_id=document.id, unit_number=position + 1,
                title=node.title, description=node.description, position=position,
                number=node.number, pages=node.pages, official_hours=node.hours,
                page_reference=", ".join(map(str, node.pages))[:100] or None,
            )
            self.db.add(unit)
            self.db.flush()
            add_topics(node.topics, unit, None, (node.title,))

        if len(topic_rows) != len(vectors):
            raise DocumentConflict(
                "The draft no longer matches its prepared embeddings. Confirm it again."
            )
        self.db.add_all(topic_rows)
        previous_active = self.db.scalar(select(SyllabusDocument.id).where(
            SyllabusDocument.course_id == document.course_id,
            SyllabusDocument.is_active.is_(True),
        ))
        self.db.execute(update(SyllabusDocument).where(
            SyllabusDocument.course_id == document.course_id,
            SyllabusDocument.is_active.is_(True),
        ).values(is_active=False))
        document.is_active = True
        document.confirmed_at = func.now()
        self.db.flush()
        self.link_previous_version(document, previous_active)
        self.db.commit()

    def link_previous_version(self, document, previous_active):
        """Record which new topic each superseded topic became, for student history.

        Activation must not depend on this, so a failure is logged and the version
        still goes live with its own topics intact.
        """
        if previous_active is None or previous_active == document.id:
            return
        try:
            with self.db.begin_nested():
                links = link_versions(self.db, document.course_id, previous_active, document.id)
            logger.info("Linked %s topics from syllabus version %s into %s",
                        links, previous_active, document.id)
        except Exception:
            logger.exception("Could not link syllabus version %s into %s for course %s",
                             previous_active, document.id, document.course_id)

