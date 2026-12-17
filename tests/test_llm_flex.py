"""Lecture notes try Gemini's half-price tier first and never depend on it."""
import pytest

from app.ai.llm import llm_client as client_module
from app.ai.llm import merge_notes, notes
from app.ai.llm.llm_client import LLMClient, record_calls


@pytest.fixture
def client(monkeypatch):
    monkeypatch.delenv("GEMINI_FLEX", raising=False)
    made = LLMClient.__new__(LLMClient)
    made.primary_provider, made.fallback_providers = "gemini", ["groq"]
    made.groq_client = made.gemini_client = made.ollama_client = object()
    made.models = {"gemini": "g", "groq": "q", "ollama": "o"}
    made._last_usage = None
    made.tiers = []
    made.flex_error = None

    def gemini(self, prompt, model, mime, timeout=None, service_tier=None):
        self.tiers.append(service_tier)
        if service_tier == "flex" and self.flex_error:
            raise self.flex_error
        return {"tier": service_tier}

    monkeypatch.setattr(LLMClient, "_call_gemini", gemini)
    monkeypatch.setattr(client_module.time, "sleep", lambda _: None)
    return made


def test_background_work_uses_flex_and_everything_else_does_not(client):
    assert client.generate_content("p", economy=True) == {"tier": "flex"}
    assert client.generate_content("p") == {"tier": None}


def test_a_busy_flex_falls_back_to_the_same_model_and_is_not_asked_again(client):
    client.flex_error = RuntimeError("503 UNAVAILABLE")
    with record_calls() as calls:
        assert client.generate_content("p", economy=True) == {"tier": None}
        assert client.generate_content("p", economy=True) == {"tier": None}
    assert client.tiers == ["flex", None, None]
    assert [(c["model"], c["ok"]) for c in calls] == [("g", False), ("g", True), ("g", True)]


def test_flex_is_tried_again_after_the_pause(client):
    client.flex_error = RuntimeError("503 UNAVAILABLE")
    client.generate_content("p", economy=True)
    client.flex_error, client._flex_paused_until = None, 0.0
    assert client.generate_content("p", economy=True) == {"tier": "flex"}


@pytest.mark.parametrize("error, hours", [
    ("503 UNAVAILABLE", 0.5),
    ("429 RESOURCE_EXHAUSTED generate_content_free_tier_requests", 24),
    ("400 INVALID_ARGUMENT service_tier", 24),
])
def test_a_key_without_flex_is_not_asked_every_half_hour(client, monkeypatch, error, hours):
    monkeypatch.setattr(client_module.time, "monotonic", lambda: 0.0)
    client.flex_error = RuntimeError(error)
    client.generate_content("p", economy=True)
    assert client._flex_paused_until == hours * 3600


def test_an_unreadable_answer_does_not_pause_flex(client):
    client.flex_error = ValueError("bad json")
    client.generate_content("p", economy=True)
    client.generate_content("p", economy=True)
    assert client.tiers == ["flex", None, "flex", None]


def test_it_can_be_turned_off_and_respects_a_pinned_provider(client, monkeypatch):
    monkeypatch.setattr(LLMClient, "_call_groq", lambda *a, **k: {"from": "groq"})
    assert client.generate_content("p", economy=True, provider="groq") == {"from": "groq"}
    monkeypatch.setenv("GEMINI_FLEX", "off")
    assert client.generate_content("p", economy=True) == {"tier": None}


def test_both_notes_calls_ask_for_the_cheaper_tier(monkeypatch):
    asked = []

    def stop(**options):
        asked.append(options.get("economy"))
        raise RuntimeError("stop here")

    for module in (notes, merge_notes):
        monkeypatch.setattr(module.llm_client, "generate_content", stop, raising=False)
    with pytest.raises(RuntimeError):
        notes.generate_notes("transcript")
    with pytest.raises(RuntimeError):
        merge_notes.merge_notes([{"title": "a"}])
    assert asked == [True, True]
