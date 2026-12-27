"""The hosted path: Groq for lecture audio, Cloudflare for embeddings, no Docling.

No network: every hosted call is replaced by a fake that records what it was sent.
"""
import io
import math
import wave
from array import array
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from app.ai.speech import cloud_transcription, transcription
from app.ai.syllabus import parser as syllabus_parser
from app.core.config import settings
from app.rag import cloud_embeddings, embeddings
from app.services import job_queue

RATE = cloud_transcription.RATE


def write_wav(path, spans):
    """spans: list of (seconds, loud) — a 440 Hz tone when loud, silence otherwise."""
    samples = array("h")
    for seconds, loud in spans:
        for i in range(int(seconds * RATE)):
            samples.append(int(8000 * math.sin(2 * math.pi * 440 * i / RATE)) if loud else 0)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(RATE)
        handle.writeframes(samples.tobytes())
    return len(samples)


# --------------------------------------------------------------- audio pieces


def test_pieces_cover_the_whole_recording_and_cut_in_the_pause(tmp_path):
    path = tmp_path / "lecture.wav"
    # Speech for 50 s, a 2 s pause, speech again: with 60 s pieces the search window
    # is 40–60 s, and the only quiet moment in it is 50–52 s.
    total = write_wav(path, [(50, True), (2, False), (40, True)])

    found = list(cloud_transcription.pieces(str(path), piece_seconds=60))

    assert sum(len(pcm) for _, pcm in found) == total
    assert len(found) == 2
    first_cut = found[1][0]
    assert 50 <= first_cut <= 52
    assert found[0][0] == 0


def test_a_short_recording_is_one_piece(tmp_path):
    path = tmp_path / "short.wav"
    total = write_wav(path, [(5, True)])
    found = list(cloud_transcription.pieces(str(path)))
    assert len(found) == 1 and len(found[0][1]) == total


class FakeTranscriptions:
    def __init__(self):
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return {"language": "English", "segments": [
            {"text": " first ", "start": 0.0, "end": 2.0},
            {"text": "", "start": 2.0, "end": 3.0},
            {"text": "second", "start": 3.0, "end": 5.5},
        ]}


def test_transcripts_are_timestamped_from_the_start_of_the_recording(tmp_path, monkeypatch):
    path = tmp_path / "lecture.wav"
    write_wav(path, [(10, True)])
    fake = FakeTranscriptions()
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setattr(cloud_transcription, "_groq",
                        lambda: SimpleNamespace(audio=SimpleNamespace(transcriptions=fake)))
    monkeypatch.setattr(cloud_transcription, "pieces", lambda _path: iter([
        (0.0, array("h", [0] * RATE)), (480.0, array("h", [0] * RATE))]))

    result = cloud_transcription.transcribe_audio(str(path), ["Breadth-first search"])

    assert result["language"] == "en"
    assert [s["start"] for s in result["segments"]] == [0.0, 3.0, 480.0, 483.0]
    assert result["transcript"] == "first second first second"
    assert fake.calls[0]["model"] == settings.GROQ_LECTURE_STT_MODEL
    assert fake.calls[0]["response_format"] == "verbose_json"
    assert "Breadth-first search" in fake.calls[0]["prompt"]
    assert fake.calls[0]["file"][1][:4] == b"RIFF"


def test_groq_without_a_key_says_so(tmp_path, monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    with pytest.raises(cloud_transcription.CloudTranscriptionUnavailable):
        cloud_transcription.transcribe_audio(str(tmp_path / "x.wav"))


@pytest.mark.parametrize("setting,installed,expected", [
    ("auto", True, "local"), ("auto", False, "groq"),
    ("groq", True, "groq"), ("local", False, "local"),
])
def test_transcription_provider(monkeypatch, setting, installed, expected):
    monkeypatch.setattr(settings, "TRANSCRIPTION_PROVIDER", setting)
    monkeypatch.setattr(transcription, "local_available", lambda: installed)
    assert transcription.provider() == expected


# ---------------------------------------------------------------- embeddings


@pytest.mark.parametrize("setting,local,cloud,expected", [
    ("auto", True, True, "local"),
    ("auto", False, True, "cloudflare"),
    ("auto", False, False, "none"),
    ("cloudflare", True, True, "cloudflare"),
    ("cloudflare", True, False, "none"),
    ("local", False, True, "none"),
])
def test_embedding_provider(monkeypatch, setting, local, cloud, expected):
    monkeypatch.setattr(settings, "EMBEDDING_PROVIDER", setting)
    monkeypatch.setattr(embeddings, "local_available", lambda: local)
    monkeypatch.setattr(cloud_embeddings, "available", lambda: cloud)
    assert embeddings.provider() == expected
    assert embeddings.embeddings_available() == (expected != "none")


class FakeResponse:
    def __init__(self, status, payload):
        self.status_code, self._payload = status, payload

    def json(self):
        return self._payload


class FakeHttp:
    def __init__(self, status=200):
        self.status, self.sent = status, []

    def post(self, url, headers, json):
        self.sent.append((url, headers, json))
        rows = [[3.0, 4.0] + [0.0] * 382 for _ in json["text"]]
        return FakeResponse(self.status, {"success": True, "result": {"data": rows}})


@pytest.fixture
def cloudflare(monkeypatch):
    http = FakeHttp()
    monkeypatch.setattr(settings, "EMBEDDING_PROVIDER", "cloudflare")
    monkeypatch.setattr(settings, "CLOUDFLARE_ACCOUNT_ID", "acct")
    monkeypatch.setattr(settings, "CLOUDFLARE_AI_TOKEN", "token")
    monkeypatch.setattr(cloud_embeddings, "_http", lambda: http)
    return http


def test_cloudflare_is_asked_for_cls_pooling_and_vectors_are_unit_length(cloudflare):
    vectors = embeddings.embed_documents([f"passage {i}" for i in range(120)])

    assert len(vectors) == 120 and len(cloudflare.sent) == 3  # batches of 50
    url, headers, body = cloudflare.sent[0]
    assert url.endswith("/accounts/acct/ai/run/@cf/baai/bge-small-en-v1.5")
    assert headers["Authorization"] == "Bearer token"
    assert body["pooling"] == "cls"
    assert vectors[0][:2] == [0.6, 0.8]


def test_queries_carry_the_same_instruction_as_the_local_path(cloudflare):
    embeddings.embed_query("why does greedy fail?")
    assert cloudflare.sent[0][2]["text"] == [
        embeddings.QUERY_INSTRUCTION + "why does greedy fail?"]


def test_a_cloudflare_failure_is_treated_like_a_missing_model(cloudflare):
    cloudflare.status = 429
    with pytest.raises(embeddings.EmbeddingsUnavailable):
        embeddings.embed_query("anything")


def test_no_provider_raises_the_named_error(monkeypatch):
    monkeypatch.setattr(embeddings, "provider", lambda: "none")
    with pytest.raises(embeddings.EmbeddingsUnavailable):
        embeddings.embed_documents(["text"])


# ------------------------------------------------------------ syllabus, jobs


def make_docx(path):
    w = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<w:document xmlns:w="{w}"><w:body>
<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>Unit 1: Graphs</w:t></w:r></w:p>
<w:p><w:r><w:t>Breadth-first</w:t></w:r><w:r><w:tab/><w:t>search</w:t></w:r></w:p>
<w:tbl><w:tr><w:tc><w:p><w:r><w:t>Week 1</w:t></w:r></w:p></w:tc>
<w:tc><w:p><w:r><w:t>Dijkstra</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
</w:body></w:document>"""
    with ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", xml)
    return path


def test_word_documents_are_read_without_docling(tmp_path, monkeypatch):
    monkeypatch.setattr(syllabus_parser, "docling_installed", lambda: False)
    path = make_docx(tmp_path / "syllabus.docx")
    result = syllabus_parser.SyllabusParser().parse_document(path)
    text = result["pages"][0]["text"]
    assert "# Unit 1: Graphs" in text
    assert "Breadth-first search" in text
    assert "| Week 1 | Dijkstra |" in text


def test_pdfs_are_read_without_docling(tmp_path, monkeypatch):
    import pymupdf

    monkeypatch.setattr(syllabus_parser, "docling_installed", lambda: False)
    monkeypatch.setattr(syllabus_parser.SyllabusParser, "_docling",
                        staticmethod(lambda path: pytest.fail("Docling was called")))
    path = tmp_path / "syllabus.pdf"
    pdf = pymupdf.open()
    pdf.new_page().insert_text((72, 72), "Unit 2: Dynamic programming")
    pdf.save(path)
    result = syllabus_parser.SyllabusParser().parse_document(path)
    assert "Dynamic programming" in result["pages"][0]["text"]
    assert any("built-in PDF reader" in warning for warning in result["warnings"])


def test_in_process_jobs_ignore_the_queue(monkeypatch):
    monkeypatch.setattr(job_queue.shared_state, "redis_client",
                        lambda: pytest.fail("the queue was consulted"))
    monkeypatch.setattr(settings, "LECTURE_JOBS", "in_process")
    assert job_queue.lecture_queue() is None
