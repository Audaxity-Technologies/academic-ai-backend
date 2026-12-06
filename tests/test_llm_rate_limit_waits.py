"""A caller that can afford to wait rides out per-minute rate limits.

Syllabus alignment verifies a lecture in many chunks and used to fail the whole
lecture the first time every provider answered 429 (Gemini over quota, Groq over
its tokens-per-minute budget). Extraction right after a realignment failed the
same way. The wait is opt-in, bounded, and only for rate limits.
"""
import pytest

from app.ai.llm import llm_client as client_module
from app.ai.llm.llm_client import LLMClient, rate_limit_wait

GEMINI_QUOTA = "ClientError: 429 RESOURCE_EXHAUSTED. You exceeded your current quota."
GROQ_TPM = ("RateLimitError: Error code: 429 - Rate limit reached for model on tokens per "
            "minute (TPM): Limit 8000, Used 7900. Please try again in 7.5s.")


def build_client(monkeypatch, groq_answers):
    """Gemini always over quota; Groq follows `groq_answers` (an exception or a dict)."""
    client = LLMClient.__new__(LLMClient)
    client.primary_provider, client.fallback_providers = "gemini", ["groq"]
    client.groq_client = client.gemini_client = client.ollama_client = object()
    client.models = {"gemini": "g", "groq": "q", "ollama": "o"}
    client._last_usage = None
    slept = []
    monkeypatch.setattr(client_module.time, "sleep", slept.append)
    answers = iter(groq_answers)

    def gemini_call(self, *args, **kwargs):
        raise RuntimeError(GEMINI_QUOTA)

    def groq_call(self, *args, **kwargs):
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(LLMClient, "_call_gemini", gemini_call)
    monkeypatch.setattr(LLMClient, "_call_groq", groq_call)
    return client, slept


def test_waits_out_a_rate_limit_then_succeeds(monkeypatch):
    client, slept = build_client(monkeypatch, [RuntimeError(GROQ_TPM), {"ok": True}])
    assert client.generate_content("p", max_retries=1, rate_limit_waits=3) == {"ok": True}
    assert slept == [7.5]  # Groq's own retry-after, the shortest stated


def test_default_still_fails_fast(monkeypatch):
    client, slept = build_client(monkeypatch, [RuntimeError(GROQ_TPM), {"ok": True}])
    with pytest.raises(Exception, match="All providers failed"):
        client.generate_content("p", max_retries=1)
    assert slept == []


def test_other_failures_are_not_retried(monkeypatch):
    client, slept = build_client(monkeypatch, [RuntimeError("500 Internal Server Error")])
    client.primary_provider, client.fallback_providers = "groq", []  # Groq alone
    with pytest.raises(Exception, match="All providers failed"):
        client.generate_content("p", max_retries=1, rate_limit_waits=3)
    assert slept == []


def test_waits_are_bounded(monkeypatch):
    long_wait = RuntimeError(GROQ_TPM.replace("7.5s", "5m"))
    client, slept = build_client(monkeypatch, [long_wait] * 3)
    with pytest.raises(Exception, match="All providers failed"):
        client.generate_content("p", max_retries=1, rate_limit_waits=2)
    assert slept == [30.0, 30.0]  # capped wait, at most `rate_limit_waits` rounds


def test_rate_limit_wait_reads_failures():
    assert rate_limit_wait([]) is None
    assert rate_limit_wait([{"rate_limited": False, "retry_after_seconds": None}]) is None
    assert rate_limit_wait([{"rate_limited": True, "retry_after_seconds": None}]) == 5.0
    assert rate_limit_wait([{"rate_limited": True, "retry_after_seconds": 12.0},
                            {"rate_limited": True, "retry_after_seconds": 3.0}]) == 3.0


def test_alignment_and_extraction_opt_in(monkeypatch):
    from app.ai.syllabus import alignment, structurer

    seen = {}
    monkeypatch.setattr(alignment.llm_client, "generate_content",
                        lambda **kw: seen.setdefault("verify", kw) and {"verifications": []})
    alignment.SyllabusAlignmentEngine.verify("chunk", [])
    assert seen["verify"]["rate_limit_waits"] == alignment.VERIFY_RATE_LIMIT_WAITS > 0

    def structure(**kw):
        seen["structure"] = kw
        raise RuntimeError("stop here")
    monkeypatch.setattr(structurer.llm_client, "generate_content", structure)
    with pytest.raises(RuntimeError, match="stop here"):
        structurer.SyllabusStructurer().structure_syllabus("Unit 1 Introduction")
    assert seen["structure"]["rate_limit_waits"] > 0
