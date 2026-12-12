from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy.dialects import postgresql

from app.ai.syllabus import alignment
from app.ai.syllabus.alignment import SyllabusAlignmentEngine, Verification, coverage_stats, topic_scope


def topic(embedding=True):
    return SimpleNamespace(id=uuid4(), title="Transactions", description=None,
                           embedding=[0.1] * 384 if embedding else None, parent=None, unit=None)


def test_scope_and_cosine_sql():
    db = Mock()
    db.scalars.return_value = []
    course, version = uuid4(), uuid4()
    assert SyllabusAlignmentEngine(db).retrieve(topic_scope(course, version), [0.1] * 384, 10) == []
    sql = db.scalars.call_args.args[0].compile(dialect=postgresql.dialect())
    assert "syllabus_topics.course_id =" in str(sql)
    assert "syllabus_topics.syllabus_document_id =" in str(sql)
    assert "embedding IS NOT NULL" in str(sql) and "<=>" in str(sql)
    assert course in sql.params.values() and version in sql.params.values()


def test_strongest_status_exact_evidence_and_full_denominator(monkeypatch):
    taught, partial, mentioned, absent = topic(), topic(False), topic(), topic()
    db = Mock()
    db.scalars.return_value = [taught, partial, mentioned, absent]
    engine = SyllabusAlignmentEngine(db)
    transcript = "Transactions are atomic. Savepoints help. Indexes. Transactions again."
    chunks = [(0, transcript[:50]), (50, transcript[50:])]
    monkeypatch.setattr(alignment, "transcript_chunks", lambda *_: iter(chunks))
    monkeypatch.setattr(alignment, "embed_query", lambda _: [0.1] * 384)
    monkeypatch.setattr(alignment, "embed_documents", lambda _: [[0.2] * 384])
    engine.retrieve = Mock(return_value=[taught, partial, mentioned, absent])

    def verdict(topic, status, confidence, *excerpts):
        return Verification(topic_id=topic.id, status=status, confidence=confidence, excerpts=list(excerpts))

    engine.verify = Mock(side_effect=[
        [verdict(taught, "covered", .8, "Transactions are atomic.", "Transactions are atomic."),
         verdict(partial, "partially_covered", .7, "Savepoints help."),
         verdict(mentioned, "mentioned", .6, "Indexes."),
         verdict(absent, "covered", .99, "Invented quote")],
        [verdict(taught, "mentioned", .99, "Transactions again.")],
    ])
    rows = engine.align(transcript, topic_scope(uuid4(), uuid4()), [
        {"text": "Transactions are atomic.", "start": 1.0, "end": 3.0},
    ])
    assert [row["status"] for row in rows] == ["covered", "partially_covered", "mentioned", "not_covered"]
    assert rows[0]["confidence"] == .8
    assert len(rows[0]["evidence"]) == 2
    assert rows[0]["evidence"][0]["start_time"] == 1.0
    assert rows[0]["evidence"][1]["start_time"] is None
    assert rows[3]["needs_review"] and not rows[3]["evidence"]
    assert partial.embedding == [0.2] * 384
    assert coverage_stats(row["status"] for row in rows)["coverage_percentage"] == 37.5


def test_invalid_response_and_unknown_candidate(monkeypatch):
    candidate = topic()
    monkeypatch.setattr(alignment, "embed_query", lambda _: [0.1] * 384)
    db = Mock()
    db.scalars.return_value = [candidate]
    engine = SyllabusAlignmentEngine(db)
    engine.retrieve = Mock(return_value=[candidate])
    client = Mock()
    monkeypatch.setattr(alignment, "llm_client", client)
    client.generate_content.return_value = {"verifications": [{"topic_id": "fake"}]}
    with pytest.raises(alignment.UnusableVerification, match="no usable answer"):
        engine.align("A transcript.", topic_scope(uuid4(), uuid4()))
    with pytest.raises(ValidationError):
        engine.checked_verdicts("A transcript.", [candidate])
    client.generate_content.return_value = {"verifications": [
        {"topic_id": str(uuid4()), "status": "mentioned", "confidence": 1, "excerpts": ["A transcript."]}
    ]}
    with pytest.raises(alignment.UnusableVerification, match="candidate UUID"):
        engine.checked_verdicts("A transcript.", [candidate])
    engine.retrieve.side_effect = RuntimeError("retrieval failed")
    with pytest.raises(RuntimeError, match="retrieval failed"):
        engine.align("A transcript.", topic_scope(uuid4(), uuid4()))


def test_one_unusable_chunk_does_not_discard_the_lecture(monkeypatch):
    candidate = topic()
    db = Mock()
    db.scalars.return_value = [candidate]
    engine = SyllabusAlignmentEngine(db)
    engine.retrieve = Mock(return_value=[candidate])
    monkeypatch.setattr(alignment, "embed_query", lambda _: [0.1] * 384)
    monkeypatch.setattr(alignment, "transcript_chunks", lambda *_: iter([
        (0, "Unverifiable section."), (22, "Transactions are atomic."),
    ]))
    engine.verify = Mock(side_effect=[
        [Verification(topic_id=uuid4(), status="covered", confidence=1, excerpts=["Invented"])],
        [Verification(topic_id=candidate.id, status="covered", confidence=.8,
                      excerpts=["Transactions are atomic."])],
    ])
    rows = engine.align("Unverifiable section.Transactions are atomic.",
                        topic_scope(uuid4(), uuid4()))
    assert rows[0]["status"] == "covered"
    assert rows[0]["evidence"][0]["text"] == "Transactions are atomic."
    assert (engine.unverified_chunks, engine.verified_chunks) == (1, 1)
    assert "1 transcript section could not be verified" in engine.warning


def test_chunks_overlap_and_always_advance():
    transcript = " ".join(f"Sentence {index} about transactions." for index in range(40))
    windows = list(alignment.transcript_chunks(transcript, 120, 40))
    assert len(windows) > 1
    assert "".join(chunk for _, chunk in windows) != transcript  # overlapping windows repeat text
    assert [offset for offset, _ in windows] == sorted({offset for offset, _ in windows})
    for (offset, chunk), (following, _) in zip(windows, windows[1:], strict=False):
        assert transcript[offset:offset + len(chunk)] == chunk
        assert offset < following <= offset + len(chunk)
    last_offset, last_chunk = windows[-1]
    assert last_offset + len(last_chunk) == len(transcript)
    assert list(alignment.transcript_chunks(transcript, 120, 10_000)) == list(
        alignment.transcript_chunks(transcript, 120, 60)
    )


def test_no_topics_and_no_candidates(monkeypatch):
    db = Mock()
    db.scalars.return_value = []
    engine = SyllabusAlignmentEngine(db)
    assert engine.align(None, topic_scope(uuid4(), None)) == []
    assert coverage_stats([])["coverage_percentage"] == 0
    db.scalars.return_value = [topic()]
    engine.retrieve = Mock(return_value=[])
    monkeypatch.setattr(alignment, "embed_query", lambda _: [0.1] * 384)
    assert engine.align("An unrelated lecture.", topic_scope(uuid4(), None))[0]["status"] == "not_covered"


def test_whisper_generator_preserves_offsets(monkeypatch):
    from app.ai.speech import transcription

    segments = iter([SimpleNamespace(text=" Atomicity", start=1, end=2),
                     SimpleNamespace(text=" means all or nothing.", start=2, end=4)])
    model = Mock()
    model.transcribe.return_value = segments, SimpleNamespace(language="en")
    monkeypatch.setattr(transcription, "get_model", lambda: model)
    result = transcription.transcribe_audio("fixture.wav")
    assert result["transcript"] == "Atomicity means all or nothing."
    assert [(item["start"], item["end"]) for item in result["segments"]] == [(1, 2), (2, 4)]



def test_planned_topics_become_one_hotwords_hint(monkeypatch):
    from app.ai.speech import transcription

    model = Mock()
    model.transcribe.return_value = iter([]), SimpleNamespace(language="en")
    monkeypatch.setattr(transcription, "get_model", lambda: model)
    transcription.transcribe_audio("fixture.wav", topic_hints=["Reflexive pronouns", " reflexive  pronouns ", "", "Intensive pronouns"])
    assert model.transcribe.call_args.kwargs["hotwords"] == (
        "Topics covered in this lecture: Reflexive pronouns; Intensive pronouns.")


def test_no_planned_topics_means_no_hint(monkeypatch):
    from app.ai.speech import transcription

    model = Mock()
    model.transcribe.return_value = iter([]), SimpleNamespace(language="en")
    monkeypatch.setattr(transcription, "get_model", lambda: model)
    transcription.transcribe_audio("fixture.wav")
    assert "hotwords" not in model.transcribe.call_args.kwargs
    assert transcription.topic_hint([" ", None]) is None


def test_a_long_plan_is_cut_to_whole_topics_within_the_prompt_budget():
    from app.ai.speech import transcription

    hint = transcription.topic_hint([f"Topic number {i} with a fairly long title" for i in range(40)])
    assert len(hint) <= transcription.MAX_HINT_CHARS
    assert hint.endswith("title.")
