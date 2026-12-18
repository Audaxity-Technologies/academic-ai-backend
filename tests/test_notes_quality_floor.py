"""Notes are written by a good model or not at all."""
import pytest

from app.ai.llm import llm_client as client_module
from app.ai.llm import merge_notes, notes
from app.ai.llm.llm_client import LLMClient, ProvidersUnavailable, ai_failure_detail


def test_the_small_local_model_is_left_out_when_asked(monkeypatch):
    client = LLMClient.__new__(LLMClient)
    client.primary_provider, client.fallback_providers = "gemini", ["groq", "ollama"]
    client.groq_client = client.gemini_client = client.ollama_client = object()
    client.models = {"gemini": "g", "groq": "q", "ollama": "o"}
    client._last_usage = None

    def out(self, *args, **kwargs):
        raise RuntimeError("429 quota")

    monkeypatch.setattr(LLMClient, "_call_gemini", out)
    monkeypatch.setattr(LLMClient, "_call_groq", out)
    monkeypatch.setattr(LLMClient, "_call_ollama", lambda *a, **k: {"weak": True})
    monkeypatch.setattr(client_module.time, "sleep", lambda _: None)
    assert client.generate_content("p", max_retries=1) == {"weak": True}
    with pytest.raises(ProvidersUnavailable):
        client.generate_content("p", max_retries=1, local_fallback=False)


def test_notes_never_use_it_and_say_why_they_failed(monkeypatch):
    asked = []

    def out(**options):
        asked.append(options["local_fallback"])
        raise ProvidersUnavailable("all out")

    monkeypatch.setattr(notes.llm_client, "generate_content", out, raising=False)
    for chunks in (["one"], ["one", "two"]):
        with pytest.raises(ProvidersUnavailable) as failure:
            notes.generate_notes_from_transcript("t", chunks)
        assert "try again" in ai_failure_detail(failure.value, "blame the transcript")
    with pytest.raises(ProvidersUnavailable):
        merge_notes.merge_notes([{"title": "a"}])
    assert asked == [False] * 3
