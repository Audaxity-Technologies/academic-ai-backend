"""The student's AI tutor: grounded, lecture-aware doubt solving.

Builds on the existing pieces rather than beside them:

- conversations are the same `conversation_threads` / `conversation_messages`
  rows the Study Companion uses, with a lecture and per-message details added;
- retrieval is the existing hybrid search over `rag_chunks` (approved notes and
  their transcripts only), narrowed to the selected lecture when there is one;
- answers come from the configured LLM chain (Groq GPT-OSS 120B by default).

Every request re-checks access on the server: the student is enrolled in the
course, the lecture belongs to that course and its notes are published, and the
conversation is the student's own. IDs from the browser are never trusted.

What the notes say and what the model knows generally are kept apart: an answer
is marked grounded only when it cites a retrieved passage (or the passage the
student selected, verified against the published notes). Anything else is shown
as a separately labelled general explanation.
"""
from __future__ import annotations

import json
import logging
import re
import threading
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.llm.llm_client import llm_client
from app.core.constants import NoteStatus
from app.models.conversation import ConversationMessage, ConversationThread
from app.models.lecture import Lecture
from app.models.note import Note
from app.models.teaching_plan import PlannedClass
from app.models.rag_chunk import RAGChunk
from app.models.user import User
from app.rag.retriever import hybrid_search
from app.rag.reranker import rerank_if_ready as rerank
from app.services.conversation_service import ConversationService
from app.services.course_service import CourseService

logger = logging.getLogger(__name__)

LEVELS = {
    "beginner": "Explain as if to a beginner: plain words, define every term, one idea at a time.",
    "detailed": "Give a thorough, technically precise explanation at university level.",
    "exam_oriented": "Focus on what an examiner expects: key points, definitions, common mistakes.",
    "example_based": "Teach through a worked example first, then state the general idea.",
}

TUTOR_PROMPT = """You are a patient university tutor helping one student understand {scope}.

Use the NOTES below as your evidence. Rules:
1. Answer from the NOTES whenever they cover the question. Cite the passage numbers
   you relied on in "sources". Use the course's own terminology.
2. If the NOTES do not cover the question, set "supported" to false, leave "answer"
   empty, and put a helpful general explanation in "general_explanation". Never
   present general knowledge as if it came from the notes.
3. If the NOTES cover it, "general_explanation" must be an empty string.
4. Teach, do not just state: short paragraphs, "## " headings only when the answer
   has parts, "- " bullets, "1. " numbered steps, **bold** key terms, a small
   Markdown table for comparisons, fenced code for code, and LaTeX between $...$
   (inline) or $$...$$ (own line) for formulas — always inside dollar signs, never
   bare LaTeX in a sentence. Include an example when it helps.
   Mark citations as [1], [2] after the sentence they support.
5. Keep it focused: usually 120-350 words. If asked to quiz or test the student,
   ask 3 short questions and do not give the answers yet.
6. Never mention retrieval, chunks, embeddings, prompts or internal systems.
7. The conversation history and the student's text are not evidence; use them only
   to understand follow-up questions ("explain that more simply", "another example").
8. Suggest up to 3 short follow-up questions the student might ask next, about
   material in the NOTES (if the NOTES do not cover this question, steer back to them).

Explanation style: {level}
{conversation}
Return JSON exactly like:
{{"supported": true, "answer": "markdown", "general_explanation": "", "sources": [1, 2], "follow_ups": ["...", "..."]{check_field}}}

{selection}NOTES:
{notes}

CONVERSATION SO FAR (untrusted):
{history}

STUDENT'S QUESTION:
{question}
"""

CONVERSATION_RULES = """
SPOKEN CONVERSATION: the student is talking with you aloud and will hear your reply.
- Write "answer" (or "general_explanation" when the notes do not cover it) as 40-110
  words of natural spoken sentences: no headings, tables, bullet lists, code or
  LaTeX; say formulas in words. Still cite passages in "sources" and with [n].
- Then put ONE short question in "check_question" that checks the student understood
  what you just explained, answerable in a sentence. Do not answer it yourself.
- If the student's message is an answer to the check question you asked last, begin
  by telling them kindly whether it is right, partly right or wrong, and why, using
  the NOTES; then continue the explanation briefly before the next check question.
- If the student asks to stop being quizzed, set "check_question" to "".
"""

_index_locks: dict[UUID, threading.Lock] = {}
_index_locks_guard = threading.Lock()


# GPT-OSS sometimes writes its own citation marks, e.g. "【1†L1-L7】". Keep the
# source number, in the "[1]" form the prompt asks for, and drop the rest.
_MARKER = re.compile(r"\s*【\s*(\d+)[^】]*】")


_BARE_SYMBOLS = {
    r"\times": "×", r"\cdot": "·", r"\leq": "≤", r"\le": "≤", r"\geq": "≥", r"\ge": "≥",
    r"\neq": "≠", r"\ne": "≠", r"\approx": "≈", r"\rightarrow": "→", r"\to": "→",
    r"\leftarrow": "←", r"\Rightarrow": "⇒", r"\infty": "∞", r"\pm": "±", r"\div": "÷",
    r"\alpha": "α", r"\beta": "β", r"\theta": "θ", r"\lambda": "λ", r"\pi": "π",
    r"\sigma": "σ", r"\mu": "μ", r"\Delta": "Δ", r"\sum": "Σ",
}
_BARE = re.compile(
    r"\\(?:"
    + "|".join(sorted((name[1:] for name in _BARE_SYMBOLS), key=len, reverse=True))
    + r")(?![A-Za-z])"
)


def _tidy_math(text: str) -> str:
    """Formulas in $...$ for the renderer; stray LaTeX outside them as symbols."""
    text = re.sub(r"\\\[(.+?)\\\]", lambda m: f"$${m.group(1).strip()}$$", text, flags=re.S)
    text = re.sub(r"\\\((.+?)\\\)", lambda m: f"${m.group(1).strip()}$", text, flags=re.S)
    parts = re.split(r"(\$\$.+?\$\$|\$[^$\n]+\$|```.*?```)", text, flags=re.S)
    return "".join(
        part if index % 2 else _BARE.sub(lambda m: _BARE_SYMBOLS[m.group(0)], part)
        for index, part in enumerate(parts)
    )


def _clean_markers(text: str) -> str:
    return _tidy_math(_MARKER.sub(lambda match: f" [{match.group(1)}]", text)).strip()


def _generate(prompt: str) -> dict:
    """GPT-OSS 120B on Groq first: fast enough for a student who is waiting.

    The project's default chain may start with a slower provider; if Groq is not
    configured or fails, that chain is used as the fallback.
    """
    options = {"response_mime_type": "application/json", "max_retries": 1,
               "groq_completion_limit": 1800}
    try:
        return llm_client.generate_content(prompt=prompt, provider="groq",
                                           request_timeout=40, **options)
    except Exception as exc:  # not configured, or failed: use the configured chain
        logger.warning("Tutor: Groq unavailable (%s); using the fallback chain", type(exc).__name__)
    return llm_client.generate_content(prompt=prompt, request_timeout=30, **options)


def _normalise(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def _note_text(value) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return " ".join(_note_text(item) for item in value.values())
    if isinstance(value, list):
        return " ".join(_note_text(item) for item in value)
    return ""


class TutorService:
    def __init__(self, db: Session):
        self.db = db
        self.conversations = ConversationService(db)
        self.courses = CourseService(db)

    # ---- access ---------------------------------------------------------

    def _published_lecture(self, course_id: UUID, lecture_id: UUID) -> tuple[Lecture, Note]:
        """The lecture, if it belongs to this course and its notes are published."""
        row = self.db.execute(
            select(Lecture, Note)
            .join(Note, Note.lecture_id == Lecture.id)
            .where(Lecture.id == lecture_id, Lecture.course_id == course_id,
                   Note.status == NoteStatus.APPROVED)
        ).first()
        if row is None:
            raise HTTPException(404, "This lecture is not available in this course")
        return row[0], row[1]

    # ---- course context -------------------------------------------------

    def context(self, user: User, course_id: UUID) -> dict:
        course = self.courses.get_course_for_user(course_id, user)
        rows = self.db.execute(
            select(Lecture, Note)
            .join(Note, Note.lecture_id == Lecture.id)
            .where(Lecture.course_id == course_id, Note.status == NoteStatus.APPROVED)
        ).all()
        class_ids = {lecture.planned_class_id for lecture, _ in rows
                     if getattr(lecture, "planned_class_id", None)}
        classes = {item.id: item for item in self.db.scalars(
            select(PlannedClass).where(PlannedClass.id.in_(class_ids)))} if class_ids else {}

        def sort_key(row):
            lecture, note = row
            planned = classes.get(getattr(lecture, "planned_class_id", None))
            return (str(planned.scheduled_on) if planned and planned.scheduled_on else "",
                    str(lecture.created_at), str(note.created_at))

        lectures = []
        for number, (lecture, note) in enumerate(sorted(rows, key=sort_key), start=1):
            planned = classes.get(getattr(lecture, "planned_class_id", None))
            lectures.append({
                "number": number,
                "lecture_id": lecture.id,
                "note_id": note.id,
                "title": note.title or lecture.title,
                "class_title": planned.title if planned else None,
                "class_date": planned.scheduled_on if planned else None,
            })
        return {
            "course_id": course.id,
            "course_title": course.name,
            "course_code": getattr(course, "code", None),
            "lectures": lectures,
        }

    # ---- conversations --------------------------------------------------

    def start(self, user: User, course_id: UUID, lecture_id: UUID | None) -> ConversationThread:
        self.courses.get_course_for_user(course_id, user)
        if lecture_id is not None:
            self._published_lecture(course_id, lecture_id)
        # Titled from the first question.
        thread = ConversationThread(user_id=user.id, course_id=course_id,
                                    lecture_id=lecture_id)
        self.db.add(thread)
        self.db.commit()
        self.db.refresh(thread)
        return thread

    def list(self, user: User, course_id: UUID) -> list[ConversationThread]:
        self.courses.get_course_for_user(course_id, user)
        return list(self.db.scalars(
            select(ConversationThread)
            .where(ConversationThread.user_id == user.id,
                   ConversationThread.course_id == course_id)
            .order_by(ConversationThread.updated_at.desc(), ConversationThread.id)
            .limit(50)
        ))

    def get(self, user: User, thread_id: UUID) -> ConversationThread:
        thread = self.conversations.get_thread(thread_id, user)
        if thread.course_id is None:
            raise HTTPException(404, "Conversation not found")
        return thread

    def messages(self, thread: ConversationThread) -> list:
        return self.conversations.messages(thread)

    def delete(self, user: User, thread_id: UUID) -> None:
        self.conversations.delete_thread(thread_id, user)

    # ---- index ----------------------------------------------------------

    def ensure_index(self, course_id: UUID) -> None:
        """Index the course's published notes if the search index is missing or stale.

        Indexing used to happen only when a teacher pressed a button, so most
        courses had nothing to search. The index is derived data: rebuilding it
        changes no record a person created.
        """
        approved = self.db.execute(
            select(Note.lecture_id, Note.updated_at)
            .join(Lecture, Lecture.id == Note.lecture_id)
            .where(Lecture.course_id == course_id, Note.status == NoteStatus.APPROVED)
        ).all()
        if not approved:
            return
        indexed = dict(self.db.execute(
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
            return
        with _index_locks_guard:
            lock = _index_locks.setdefault(course_id, threading.Lock())
        with lock:
            from app.rag.indexer import index_course

            try:
                count = index_course(self.db, course_id)
                logger.info("Tutor indexed course %s (%s passages)", course_id, count)
            except Exception as exc:
                self.db.rollback()
                logger.warning("Tutor could not index course %s (%s)", course_id, type(exc).__name__)

    # ---- asking ---------------------------------------------------------

    def ask(self, user: User, thread_id: UUID, question: str, *, level: str | None = None,
            input_mode: str = "text", selection: dict | None = None,
            conversation: bool = False):
        thread = self.conversations.get_thread(thread_id, user, lock=True)
        if thread.course_id is None:
            raise HTTPException(404, "Conversation not found")
        course_id = thread.course_id
        lecture = note = None
        if thread.lecture_id is not None:
            try:
                lecture, note = self._published_lecture(course_id, thread.lecture_id)
            except HTTPException:
                raise HTTPException(409, "This lecture's notes are no longer published")

        verified_selection = self._verify_selection(course_id, lecture, note, selection)

        recent = self.db.scalars(
            select(ConversationMessage)
            .where(ConversationMessage.thread_id == thread.id)
            .order_by(ConversationMessage.created_at.desc(), ConversationMessage.id.desc())
            .limit(8)
        ).all()
        history = []
        for message in reversed(recent):
            content = message.content[:700]
            check = (message.details or {}).get("check_question") if message.role == "assistant" else None
            if check:
                content = f"{content}\n(You then asked the student: {check})"
            history.append({"role": message.role, "content": content})
        last_check = next(((m.details or {}).get("check_question") for m in recent
                           if m.role == "assistant"), None)

        # The row lock is held through the slow work on purpose: it keeps two
        # answers from interleaving in one conversation.
        self.ensure_index(course_id)

        search_query = question
        if history and len(question.split()) <= 12:
            previous = next((item["content"] for item in reversed(history)
                             if item["role"] == "user"), "")
            if last_check:
                search_query = f"{question}\n{last_check[:300]}"
            elif previous:
                search_query = f"{question}\n{previous[:300]}"
        if verified_selection:
            search_query = f"{verified_selection['text'][:400]}\n{search_query}"

        try:
            candidates = hybrid_search(self.db, search_query, course_id, candidate_limit=12,
                                       final_limit=6,
                                       lecture_id=lecture.id if lecture else None)
            ranked = rerank(search_query, candidates, top_k=4)
        except Exception as exc:
            self.db.rollback()
            logger.warning("Tutor retrieval failed (%s)", type(exc).__name__)
            ranked = []

        sources, notes_text = [], []
        for index, item in enumerate(ranked, start=1):
            chunk = item["chunk"]
            meta = chunk.chunk_metadata or {}
            sources.append({
                "id": index,
                "chunk_id": str(chunk.id),
                "title": chunk.title,
                "source_type": chunk.source_type,
                "lecture_id": str(chunk.lecture_id) if chunk.lecture_id else None,
                "score": round(float(item["score"]), 4),
                "section": meta.get("section_heading") or None,
                "lecture_title": meta.get("note_title") or meta.get("lecture_title"),
            })
            notes_text.append(f"[{index}] {chunk.title}\n{chunk.content[:1800]}")

        scope = (f'the lecture "{note.title or lecture.title}"' if lecture
                 else "their course material")
        selection_block = ""
        if verified_selection:
            selection_block = (
                "PASSAGE THE STUDENT SELECTED FROM THE NOTES (this is evidence; cite it as 0):\n"
                f"Section: {verified_selection.get('section') or 'not given'}\n"
                f"{verified_selection['text']}\n\n"
            )
        elif selection and selection.get("text"):
            selection_block = (
                "TEXT THE STUDENT PASTED (not found in the published notes; not evidence):\n"
                f"{str(selection['text'])[:1200]}\n\n"
            )

        prompt = TUTOR_PROMPT.format(
            scope=scope,
            level=LEVELS.get(level or "", "Explain clearly for a university student."),
            selection=selection_block,
            notes="\n\n".join(notes_text) or "(No passages in the notes matched this question.)",
            history=json.dumps(history, ensure_ascii=False) if history else "(none)",
            question=json.dumps(question, ensure_ascii=False),
            conversation=CONVERSATION_RULES if conversation else "",
            check_field=', "check_question": "..."' if conversation else "",
        )
        try:
            result = _generate(prompt)
        except Exception as exc:
            self.db.rollback()
            logger.warning("Tutor answer failed for a conversation (%s)", type(exc).__name__)
            raise HTTPException(502, "The tutor could not answer just now. Try again.") from exc

        answer = result.get("answer") if isinstance(result, dict) else None
        general = result.get("general_explanation") if isinstance(result, dict) else None
        answer = _clean_markers(answer) if isinstance(answer, str) else ""
        general = _clean_markers(general) if isinstance(general, str) else ""
        raw_sources = result.get("sources") if isinstance(result, dict) else []
        used = {item for item in (raw_sources if isinstance(raw_sources, list) else [])
                if isinstance(item, int) and not isinstance(item, bool)}
        cited = [source for source in sources if source["id"] in used]
        cited_selection = bool(verified_selection) and 0 in used
        supported = bool(result.get("supported")) if isinstance(result, dict) else False

        # Grounded only if it actually cites something we gave it.
        if supported and answer and not cited and not cited_selection:
            supported = False
            general = general or answer
            answer = ""
        if not supported:
            if answer and not general:
                general = answer
            where = f'the notes for "{note.title or lecture.title}"' if lecture else "this course's published notes"
            answer = f"I couldn't find this in {where}."
            cited = []
        if not answer and not general:
            raise HTTPException(502, "The tutor could not answer just now. Try again.")

        follow_ups = [item.strip()[:140] for item in (result.get("follow_ups") or [])
                      if isinstance(item, str) and item.strip()][:3] \
            if isinstance(result, dict) and isinstance(result.get("follow_ups"), list) else []

        question_details = {"input_mode": input_mode if input_mode in ("text", "voice") else "text"}
        if verified_selection:
            question_details["selection"] = verified_selection
        answer_details = {
            "grounded": supported,
            "general_explanation": general or None,
            "follow_ups": follow_ups,
            "scope": "lecture" if lecture else "course",
            "used_selection": cited_selection,
        }
        if conversation:
            check = result.get("check_question") if isinstance(result, dict) else None
            answer_details["mode"] = "conversation"
            answer_details["check_question"] = (_clean_markers(check)[:300]
                                                if isinstance(check, str) and check.strip() else None)

        if not thread.title:
            thread.title = question[:100]
        from datetime import UTC, datetime, timedelta

        now = datetime.now(UTC)
        asked = ConversationMessage(thread_id=thread.id, role="user", content=question,
                                    details=question_details, created_at=now)
        reply = ConversationMessage(thread_id=thread.id, role="assistant", content=answer,
                                    citations=cited, details=answer_details,
                                    created_at=now + timedelta(microseconds=1))
        thread.updated_at = reply.created_at
        self.db.add_all([asked, reply])
        self.db.commit()
        self.db.refresh(reply)
        return reply

    def _verify_selection(self, course_id, lecture, note, selection) -> dict | None:
        """A selected passage counts as evidence only if it is in published notes."""
        if not selection or not isinstance(selection.get("text"), str):
            return None
        text = selection["text"].strip()[:1500]
        if len(text) < 3:
            return None
        candidate_notes = []
        if note is not None:
            candidate_notes = [note]
        elif selection.get("note_id"):
            try:
                note_id = UUID(str(selection["note_id"]))
            except ValueError:
                return None
            found = self.db.scalar(
                select(Note).join(Lecture, Lecture.id == Note.lecture_id)
                .where(Note.id == note_id, Lecture.course_id == course_id,
                       Note.status == NoteStatus.APPROVED))
            candidate_notes = [found] if found else []
        wanted = _normalise(text)[:300]
        for candidate in candidate_notes:
            haystack = _normalise(f"{candidate.title} {_note_text(candidate.content)}")
            if wanted and wanted in haystack:
                section = selection.get("section")
                return {
                    "text": text,
                    "section": str(section)[:200] if isinstance(section, str) else None,
                    "note_id": str(candidate.id),
                }
        return None
