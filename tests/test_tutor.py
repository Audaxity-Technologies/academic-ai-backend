"""The student AI tutor: access control, grounding, selections and voice input."""
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.api.v1 import tutor as tutor_router_module
from app.api.v1.tutor import router
from app.ai.speech.question_transcription import TranscriptionFailed
from app.database.dependencies.auth import get_current_user
from app.database.dependencies.database import get_db
from app.models.conversation import ConversationThread
from app.services import tutor_service
from app.services.course_service import CourseService
from app.services.tutor_service import TutorService

NOTE_CONTENT = {
    "sections": [{
        "heading": "Second Normal Form",
        "explanation": "A table is in 2NF when it is in 1NF and every non-key attribute "
                       "depends on the whole primary key, not part of it.",
    }]
}


@pytest.fixture
def setup(monkeypatch):
    user = SimpleNamespace(id=uuid4(), role="student")
    db = Mock()
    db.scalars.return_value.all.return_value = []
    monkeypatch.setattr(CourseService, "get_course_for_user", Mock())
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db] = lambda: db
    return TestClient(app), db, user


def _lecture_thread(db, user):
    course_id, lecture_id = uuid4(), uuid4()
    thread = ConversationThread(id=uuid4(), user_id=user.id, course_id=course_id,
                                lecture_id=lecture_id)
    lecture = SimpleNamespace(id=lecture_id, title="Normalization", course_id=course_id)
    note = SimpleNamespace(id=uuid4(), title="Normalization", content=NOTE_CONTENT)
    db.scalar.return_value = thread
    db.execute.return_value.first.return_value = (lecture, note)
    return thread, lecture, note


def _chunk(lecture_id):
    return SimpleNamespace(
        id=uuid4(), title="Second Normal Form", source_type="note_section",
        lecture_id=lecture_id, content=NOTE_CONTENT["sections"][0]["explanation"],
        chunk_metadata={"section_heading": "Second Normal Form", "note_title": "Normalization"},
    )


def _wire(monkeypatch, lecture, answer):
    monkeypatch.setattr(TutorService, "ensure_index", Mock())
    search = Mock(return_value=[_chunk(lecture.id)])
    monkeypatch.setattr(tutor_service, "hybrid_search", search)
    monkeypatch.setattr(tutor_service, "rerank",
                        lambda query, chunks, top_k: [{"chunk": c, "score": 0.9} for c in chunks])
    llm = Mock(return_value=answer)
    monkeypatch.setattr(tutor_service.llm_client, "generate_content", llm)
    return search, llm


def test_someone_elses_conversation_is_not_found(setup):
    client, db, user = setup
    db.scalar.return_value = None
    thread_id = uuid4()
    assert client.get(f"/tutor/conversations/{thread_id}").status_code == 404
    assert client.post(f"/tutor/conversations/{thread_id}/messages",
                       json={"content": "Why 2NF?"}).status_code == 404
    query = db.scalar.call_args.args[0]
    assert "conversation_threads.user_id =" in str(query)
    assert user.id in query.compile().params.values()


def test_unenrolled_student_is_refused_everywhere(setup, monkeypatch):
    client, db, _ = setup
    monkeypatch.setattr(CourseService, "get_course_for_user",
                        Mock(side_effect=HTTPException(403, "No access")))
    course_id = uuid4()
    assert client.get(f"/tutor/courses/{course_id}").status_code == 403
    assert client.get("/tutor/conversations", params={"course_id": str(course_id)}).status_code == 403
    assert client.post("/tutor/conversations", json={"course_id": str(course_id)}).status_code == 403
    db.add.assert_not_called()


def test_a_lecture_from_another_course_cannot_be_chosen(setup):
    client, db, _ = setup
    db.execute.return_value.first.return_value = None
    response = client.post("/tutor/conversations",
                           json={"course_id": str(uuid4()), "lecture_id": str(uuid4())})
    assert response.status_code == 404
    query = str(db.execute.call_args.args[0])
    assert "lectures.course_id =" in query and "notes.status =" in query
    db.add.assert_not_called()


def test_grounded_answer_is_scoped_to_the_lecture_and_cited(setup, monkeypatch):
    _, db, user = setup
    thread, lecture, _ = _lecture_thread(db, user)
    search, llm = _wire(monkeypatch, lecture, {
        "supported": True, "answer": "2NF removes **partial dependencies** [1].",
        "general_explanation": "", "sources": [1], "follow_ups": ["What is 3NF?"],
    })
    reply = TutorService(db).ask(user, thread.id, "Why do we need 2NF if we have 1NF?")
    assert search.call_args.kwargs["lecture_id"] == lecture.id
    assert "Second Normal Form" in llm.call_args.kwargs["prompt"]
    assert reply.content.startswith("2NF removes")
    assert reply.details["grounded"] is True and reply.details["scope"] == "lecture"
    assert reply.citations[0]["section"] == "Second Normal Form"
    assert reply.details["follow_ups"] == ["What is 3NF?"]
    asked, answered = db.add_all.call_args.args[0]
    assert asked.role == "user" and asked.details == {"input_mode": "text"}


def test_an_uncited_answer_is_shown_as_general_not_as_the_notes(setup, monkeypatch):
    _, db, user = setup
    thread, lecture, _ = _lecture_thread(db, user)
    _wire(monkeypatch, lecture, {
        "supported": True, "answer": "Quantum tunnelling lets particles cross barriers.",
        "general_explanation": "", "sources": [], "follow_ups": [],
    })
    reply = TutorService(db).ask(user, thread.id, "What is quantum tunnelling?",
                                 input_mode="voice")
    assert reply.content == 'I couldn\'t find this in the notes for "Normalization".'
    assert reply.details["grounded"] is False
    assert "tunnelling" in reply.details["general_explanation"]
    assert reply.citations == []
    asked = db.add_all.call_args.args[0][0]
    assert asked.details["input_mode"] == "voice"


def test_no_matching_notes_still_answers_honestly(setup, monkeypatch):
    _, db, user = setup
    thread, lecture, _ = _lecture_thread(db, user)
    _, llm = _wire(monkeypatch, lecture, {
        "supported": False, "answer": "", "general_explanation": "In general...",
        "sources": [], "follow_ups": [],
    })
    monkeypatch.setattr(tutor_service, "hybrid_search", Mock(return_value=[]))
    reply = TutorService(db).ask(user, thread.id, "Who won the 1998 World Cup?")
    assert "No passages in the notes matched" in llm.call_args.kwargs["prompt"]
    assert reply.details == {**reply.details, "grounded": False,
                             "general_explanation": "In general..."}


def test_a_selected_passage_counts_only_if_it_is_in_the_published_notes(setup, monkeypatch):
    _, db, user = setup
    thread, lecture, note = _lecture_thread(db, user)
    _, llm = _wire(monkeypatch, lecture, {
        "supported": True, "answer": "It means the whole key [0].", "general_explanation": "",
        "sources": [0], "follow_ups": [],
    })
    passage = "every non-key attribute depends on the whole primary key"
    reply = TutorService(db).ask(user, thread.id, "Explain this", selection={
        "text": passage, "section": "Second Normal Form"})
    assert "PASSAGE THE STUDENT SELECTED" in llm.call_args.kwargs["prompt"]
    assert reply.details["grounded"] is True and reply.details["used_selection"] is True
    assert db.add_all.call_args.args[0][0].details["selection"]["note_id"] == str(note.id)

    reply = TutorService(db).ask(user, thread.id, "Explain this", selection={
        "text": "Text that is nowhere in these notes at all"})
    assert "not found in the published notes; not evidence" in llm.call_args.kwargs["prompt"]
    assert reply.details["grounded"] is False


def test_an_unpublished_lecture_stops_the_conversation(setup):
    client, db, user = setup
    thread = ConversationThread(id=uuid4(), user_id=user.id, course_id=uuid4(),
                                lecture_id=uuid4())
    db.scalar.return_value = thread
    db.execute.return_value.first.return_value = None
    response = client.post(f"/tutor/conversations/{thread.id}/messages",
                           json={"content": "Why 2NF?"})
    assert response.status_code == 409
    db.add_all.assert_not_called()


def test_question_payload_is_validated(setup):
    client, db, _ = setup
    url = f"/tutor/conversations/{uuid4()}/messages"
    assert client.post(url, json={"content": "x"}).status_code == 422
    assert client.post(url, json={"content": "hello", "role": "assistant"}).status_code == 422
    assert client.post(url, json={"content": "hello", "input_mode": "telepathy"}).status_code == 422
    db.scalar.assert_not_called()


def test_transcription_accepts_audio_and_reports_failures(setup, monkeypatch):
    client, _, _ = setup
    audio = b"\x1aE\xdf\xa3" + b"0" * 2000
    monkeypatch.setattr(tutor_router_module, "transcribe_question",
                        Mock(return_value={"text": " What is a candidate key? ", "provider": "x"}))
    ok = client.post("/tutor/transcribe", files={"audio": ("q.webm", audio, "audio/webm")})
    assert ok.status_code == 200 and ok.json() == {"text": "What is a candidate key?"}

    assert client.post("/tutor/transcribe",
                       files={"audio": ("q.exe", audio, "application/octet-stream")}).status_code == 415
    assert client.post("/tutor/transcribe",
                       files={"audio": ("q.webm", b"tiny", "audio/webm")}).status_code == 422

    monkeypatch.setattr(tutor_router_module, "transcribe_question",
                        Mock(return_value={"text": "  ", "provider": "x"}))
    assert client.post("/tutor/transcribe",
                       files={"audio": ("q.webm", audio, "audio/webm")}).status_code == 422

    monkeypatch.setattr(tutor_router_module, "transcribe_question",
                        Mock(side_effect=TranscriptionFailed("none")))
    assert client.post("/tutor/transcribe",
                       files={"audio": ("q.webm", audio, "audio/webm")}).status_code == 503


def test_formulas_are_delimited_and_stray_latex_becomes_symbols():
    clean = tutor_service._clean_markers
    assert clean(r"pairs is m \times n here") == "pairs is m × n here"
    assert clean(r"inline \(a^2 + b^2\) and display \[E = mc^2\]") == \
        "inline $a^2 + b^2$ and display $$E = mc^2$$"
    assert clean(r"keep $m \times n$ as LaTeX") == r"keep $m \times n$ as LaTeX"
    assert clean(r"a \text{word} stays") == r"a \text{word} stays"


def test_model_citation_marks_become_plain_source_numbers():
    assert tutor_service._clean_markers("Codd's model【1†L1-L7】. SQL【3†L8】.") == \
        "Codd's model [1]. SQL [3]."


def test_voice_chat_keeps_answers_spoken_and_asks_the_student_back(setup, monkeypatch):
    _, db, user = setup
    thread, lecture, _ = _lecture_thread(db, user)
    _, llm = _wire(monkeypatch, lecture, {
        "supported": True, "answer": "2NF removes partial dependencies [1].",
        "general_explanation": "", "sources": [1], "follow_ups": [],
        "check_question": "What is a partial dependency?",
    })
    reply = TutorService(db).ask(user, thread.id, "What is 2NF?", input_mode="voice",
                                 conversation=True)
    assert "SPOKEN CONVERSATION" in llm.call_args.kwargs["prompt"]
    assert reply.details["mode"] == "conversation"
    assert reply.details["check_question"] == "What is a partial dependency?"

    # The student's spoken answer is read against the question they were asked.
    db.scalars.return_value.all.return_value = [reply]
    search = Mock(return_value=[_chunk(lecture.id)])
    monkeypatch.setattr(tutor_service, "hybrid_search", search)
    TutorService(db).ask(user, thread.id, "when it depends on part of the key",
                         input_mode="voice", conversation=True)
    assert "You then asked the student: What is a partial dependency?" in llm.call_args.kwargs["prompt"]
    assert "What is a partial dependency?" in search.call_args.args[1]


def test_typed_questions_do_not_get_a_check_question(setup, monkeypatch):
    _, db, user = setup
    thread, lecture, _ = _lecture_thread(db, user)
    _, llm = _wire(monkeypatch, lecture, {
        "supported": True, "answer": "Because [1].", "general_explanation": "",
        "sources": [1], "follow_ups": [], "check_question": "ignored",
    })
    reply = TutorService(db).ask(user, thread.id, "Why 2NF?")
    assert "SPOKEN CONVERSATION" not in llm.call_args.kwargs["prompt"]
    assert "check_question" not in reply.details


def test_natural_voice_is_spoken_or_reported_unavailable(setup, monkeypatch):
    client, _, _ = setup
    from app.ai.speech import answer_speech
    monkeypatch.setattr(answer_speech, "synthesize", Mock(return_value=b"RIFF0000WAVE"))
    ok = client.post("/tutor/speech", json={"text": "Hello there.", "voice": "Kore", "accent": "british"})
    assert ok.status_code == 200 and ok.headers["content-type"] == "audio/wav"
    assert answer_speech.synthesize.call_args.args == ("Hello there.", "Kore", "british")

    assert client.post("/tutor/speech", json={"text": "x" * 501}).status_code == 422
    assert client.post("/tutor/speech", json={"text": "Hi", "accent": "martian"}).status_code == 422

    monkeypatch.setattr(answer_speech, "synthesize",
                        Mock(side_effect=answer_speech.SpeechUnavailable("off")))
    assert client.post("/tutor/speech", json={"text": "Hello"}).status_code == 503

    voices = client.get("/tutor/voices").json()
    assert {"Sulafat", "Kore", "Charon"} <= {voice["id"] for voice in voices["voices"]}
    assert voices["default_accent"] == "indian"


def test_speech_parts_are_cached_and_unknown_voices_fall_back(monkeypatch):
    from app.ai.speech import answer_speech
    calls = []

    class Models:
        def generate_content(self, model, contents, config):
            calls.append(config.speech_config.voice_config.prebuilt_voice_config.voice_name)
            part = SimpleNamespace(inline_data=SimpleNamespace(data=b"\x00\x00" * 10))
            return SimpleNamespace(candidates=[SimpleNamespace(content=SimpleNamespace(parts=[part]))])

    monkeypatch.setenv("GEMINI_API_KEY", "test")
    monkeypatch.setattr(answer_speech, "_get_client", lambda: SimpleNamespace(models=Models()))
    answer_speech._cache.clear()
    first = answer_speech.synthesize("Cached sentence.", "NotAVoice")
    again = answer_speech.synthesize("Cached sentence.", "NotAVoice")
    assert first == again and first.startswith(b"RIFF")
    assert calls == [answer_speech.DEFAULT_VOICE]


def test_lectures_are_numbered_by_the_notes_page_rule():
    """A planned class counts from its date; an unplanned lecture from when it was
    recorded. The companion used to put every unplanned lecture first, so its
    "Lecture 1" could be the notes page's "Lecture 3"."""
    from datetime import UTC, date, datetime
    from types import SimpleNamespace

    from app.services.tutor_service import teaching_order

    def row(recorded, planned=None):
        lecture = SimpleNamespace(created_at=recorded)
        note = SimpleNamespace(created_at=recorded)
        return lecture, note, planned

    first = row(datetime(2026, 12, 5, 9, tzinfo=UTC),
                SimpleNamespace(scheduled_on=date(2026, 11, 30), sequence=1))
    second = row(datetime(2026, 12, 1, 9, tzinfo=UTC))
    third = row(datetime(2026, 12, 6, 9, tzinfo=UTC),
                SimpleNamespace(scheduled_on=date(2026, 12, 4), sequence=3))
    ordered = sorted([third, second, first], key=lambda item: teaching_order(*item))
    assert ordered == [first, second, third]
