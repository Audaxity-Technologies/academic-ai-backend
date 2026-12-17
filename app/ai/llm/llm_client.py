import os
import json
import random
import re
import time
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Literal
from dotenv import load_dotenv
from google import genai
from google.genai import types
from groq import Groq
from ollama import Client as OllamaClient

load_dotenv()

Provider = Literal["groq", "gemini", "ollama"]

# Per-attempt call records, collected only while `record_calls()` is active. Production
# requests leave this empty, so observing provider behaviour costs nothing by default.
_recorder: ContextVar[list | None] = ContextVar("llm_call_recorder", default=None)


@contextmanager
def record_calls():
    """Collect one record per provider attempt made inside this block."""
    calls: list[dict] = []
    token = _recorder.set(calls)
    try:
        yield calls
    finally:
        _recorder.reset(token)


def _record(**event):
    calls = _recorder.get()
    if calls is not None:
        calls.append(event)


# Context an evaluation sets so every call record can be traced back to its example.
_context: ContextVar[dict] = ContextVar("llm_call_context", default={})


@contextmanager
def call_context(**values):
    """Tag every call made inside this block, e.g. with a run id and example id."""
    token = _context.set({**_context.get(), **values})
    try:
        yield
    finally:
        _context.reset(token)


RATE_LIMIT_PATTERN = re.compile(r"rate limit|429|too many requests", re.I)
TIMEOUT_PATTERN = re.compile(r"deadline|timeout|timed out|504|read operation", re.I)
# Groq states the limit it hit and how long to wait; both are worth obeying exactly.
LIMIT_KIND_PATTERN = re.compile(r"on (tokens per minute|requests per minute|tokens per day|"
                                r"requests per day|tokens|requests)"
                                r"(?:\s*\((TPM|RPM|TPD|RPD)\))?", re.I)
# Daily limits come with compound waits ("try again in 5m24.192s").
RETRY_AFTER_PATTERN = re.compile(
    r"try again in ((?:[0-9]*\.?[0-9]+\s*(?:ms|h|m|s)(?![a-z]))+)", re.I)
DURATION_PART = re.compile(r"([0-9]*\.?[0-9]+)\s*(ms|h|m|s)", re.I)
UNIT_SECONDS = {"ms": 0.001, "s": 1, "m": 60, "h": 3600}
# Gemini's Flex tier: the same model at half the price, for work nobody is watching
# a spinner for. Google may queue a request (1-15 minutes) or turn it away when busy,
# never upgrades it by itself, and does not offer the tier to free keys.
FLEX_TIMEOUT_SECONDS = 600
# After Flex turns a request away, go straight to the normal tier for this long, so a
# lecture sent in several parts waits for a busy Flex once rather than once a part.
FLEX_PAUSE_SECONDS = 30 * 60
# A key that cannot use Flex at all (a free one, or a model without it) will not gain it
# in half an hour, and a free key has few requests a day to spend finding that out.
FLEX_REFUSED_SECONDS = 24 * 60 * 60
SHORT_WINDOW_LIMITS = {"TPM", "RPM"}
DAILY_LIMITS = {"TPD", "RPD"}


def classify_error(error: Exception) -> dict:
    """Name the failure so a timeout is never confused with a malformed answer."""
    text = str(error)
    status = getattr(error, "status_code", None) or getattr(
        getattr(error, "response", None), "status_code", None)
    if status is None:
        found = re.search(r"\b(4\d\d|5\d\d)\b", text)
        status = int(found[1]) if found else None
    rate_limited = bool(RATE_LIMIT_PATTERN.search(text)) or status == 429
    kind = None
    if rate_limited and (match := LIMIT_KIND_PATTERN.search(text)):
        label = (match[2] or match[1]).lower()
        kind = {"tokens per minute": "TPM", "requests per minute": "RPM",
                "tokens per day": "TPD", "requests per day": "RPD",
                "tokens": "TPM", "requests": "RPM"}.get(label, label.upper())
    retry_after = None
    if match := RETRY_AFTER_PATTERN.search(text):
        retry_after = round(sum(float(value) * UNIT_SECONDS[unit.lower()]
                                for value, unit in DURATION_PART.findall(match[1])), 3)
    return {
        "error_type": type(error).__name__,
        "http_status": status,
        "rate_limited": rate_limited,
        "limit_kind": kind,
        "timed_out": bool(TIMEOUT_PATTERN.search(text)) or status in (408, 504),
        "retry_after_seconds": retry_after,
        "error": f"{type(error).__name__}: {text[:300]}",
    }


class ProvidersUnavailable(Exception):
    """Every configured provider failed (over quota, rate limited, down or timing out).

    Distinct from a provider answering with something unusable, so callers can tell
    a teacher "the AI service is unavailable, try later" rather than blaming the
    input. Subclasses Exception, so existing `except Exception` handlers still apply.
    """


# Teacher-facing wording for ProvidersUnavailable, shared so every feature says the same.
PROVIDERS_UNAVAILABLE_MESSAGE = (
    "The AI service is over its usage limit or not responding right now. "
    "Nothing was lost; try again in a few minutes."
)


def ai_failure_detail(exc: BaseException, otherwise: str) -> str:
    """The message for a failed AI request.

    When every provider is out (quota, rate limit, outage) the user is told so and
    to wait, rather than a feature-specific "try again" or "try a different source"
    that sends them retrying, or blaming their input, during an outage.
    """
    return PROVIDERS_UNAVAILABLE_MESSAGE if isinstance(exc, ProvidersUnavailable) else otherwise


def rate_limit_wait(failures: list[dict], default: float = 5.0, cap: float = 30.0) -> float | None:
    """Seconds to wait before another round when a provider will free up soon, else None.

    Only a per-minute limit, or a stated retry-after within `cap`, is worth waiting
    for. A daily limit or an exhausted quota will not clear in seconds, and other
    errors are not retried blindly. Uses the shortest such wait (the first provider
    to free up), bounded by `cap`.
    """
    soon = [failure for failure in failures if failure["rate_limited"] and (
        failure["limit_kind"] in SHORT_WINDOW_LIMITS
        or (failure["retry_after_seconds"] is not None
            and failure["retry_after_seconds"] <= cap))]
    if not soon:
        return None
    stated = [f["retry_after_seconds"] for f in soon if f["retry_after_seconds"]]
    return min(cap, min(stated) if stated else default)


def usage_from(usage, fields) -> dict | None:
    """Read token counts the provider actually returned. Never estimate them."""
    if usage is None:
        return None
    prompt, completion, total = (getattr(usage, name, None) for name in fields)
    if prompt is None and completion is None and total is None:
        return None
    return {"prompt_tokens": prompt, "completion_tokens": completion,
            "total_tokens": total if total is not None else
            (prompt or 0) + (completion or 0)}


def backoff_delay(attempt: int, base: float, retry_after: float | None, cap: float = 60.0) -> float:
    """Bounded exponential backoff with jitter, honouring a provider's own retry-after."""
    if retry_after is not None:
        # Obey the provider, plus a little jitter so parallel clients do not resynchronise.
        return min(cap, retry_after + random.uniform(0, 0.5))
    return min(cap, base * (2 ** attempt)) * random.uniform(0.5, 1.0)


class LLMClient:
    def __init__(self, primary_provider: Provider = "gemini", fallback_providers: list[Provider] = None):
        self.primary_provider = primary_provider
        self.fallback_providers = fallback_providers or ["groq", "ollama"]
        
        # Initialize Groq client
        self.groq_client = Groq(api_key=os.getenv("GROQ_API_KEY")) if os.getenv("GROQ_API_KEY") else None
        
        # Initialize Gemini client
        self.gemini_client = genai.Client(api_key=os.getenv("GEMINI_API_KEY")) if os.getenv("GEMINI_API_KEY") else None
        
        # Initialize Ollama client
        self.ollama_client = OllamaClient(host='http://localhost:11434')
        
        # Model configurations
        self.models = {
            "groq": os.getenv("GROQ_MODEL", "openai/gpt-oss-120b"),
            "gemini": os.getenv("GEMINI_MODEL", "gemini-3.8-flash"),
            "ollama": os.getenv("OLLAMA_MODEL", "qwen3:8b")
        }

    def generate_content(
        self,
        prompt: str,
        response_mime_type: str = "application/json",
        max_retries: int = 3,
        base_delay: float = 2.0,
        request_timeout: float | None = None,
        groq_completion_limit: int | None = None,
        provider: Provider | None = None,
        rate_limit_waits: int = 0,
        economy: bool = False,
    ) -> dict:
        """
        Generate content using primary provider with fallback to secondary.
        Implements exponential backoff for retries.

        `provider` pins the request to one provider with no fallback. It exists for
        evaluation and diagnostics, where a provider's own failure is the measurement;
        leaving it unset keeps the configured primary and fallback chain.

        `rate_limit_waits` lets a caller that can afford to wait (background work, or
        a request with a long client budget) wait out a per-minute limit when every
        provider failed and at least one was rate limited, then try the chain again,
        at most that many times. The default keeps failing fast.

        `economy` is for background work: when Gemini is first in the chain, its
        half-price Flex tier is tried once before the chain runs as usual. Set
        GEMINI_FLEX=off to turn it off everywhere.
        """
        chain = [provider] if provider else [self.primary_provider] + self.fallback_providers
        if economy and chain[0] == "gemini" and self._flex_allowed():
            try:
                return self._generate_on_flex(prompt, response_mime_type)
            except Exception as exc:
                print(f"[LLMClient] Flex did not answer ({type(exc).__name__}); using the normal tier")
        for waited in range(rate_limit_waits + 1):
            failures: list[dict] = []
            try:
                return self._generate_once(
                    chain, failures, prompt, response_mime_type, max_retries,
                    base_delay, request_timeout, groq_completion_limit,
                )
            except Exception:
                delay = rate_limit_wait(failures)
                if delay is None or waited == rate_limit_waits:
                    raise
            print(f"[LLMClient] Rate limited on every provider; trying again in {delay:.1f} seconds")
            time.sleep(delay)

    # Class-level so a client built without __init__ (as tests do) has it too.
    _flex_paused_until = 0.0

    def _flex_allowed(self) -> bool:
        return (self.gemini_client is not None
                and os.getenv("GEMINI_FLEX", "on").strip().lower() not in {"off", "0", "false", "no"}
                and time.monotonic() >= self._flex_paused_until)

    def _generate_on_flex(self, prompt: str, response_mime_type: str) -> dict:
        """One attempt on the half-price tier. Raises on any failure."""
        model = self.models["gemini"]
        print(f"[LLMClient] Trying gemini on Flex, model: {model}")
        started_at, started = time.time(), time.monotonic()
        self._last_usage = None
        event = {"provider": "gemini", "model": model, "attempt": 1, "service_tier": "flex",
                 "started_at": started_at, "timeout_seconds": FLEX_TIMEOUT_SECONDS}
        try:
            response = self._call_gemini(
                prompt, model, response_mime_type, FLEX_TIMEOUT_SECONDS, service_tier="flex")
        except Exception as exc:
            # An unreadable answer says nothing about Flex being busy, so only a request
            # that was refused or timed out pauses it.
            detail = classify_error(exc)
            if not isinstance(exc, ValueError):
                refused = detail["http_status"] in (400, 403) or "free_tier" in str(exc)
                self._flex_paused_until = time.monotonic() + (
                    FLEX_REFUSED_SECONDS if refused else FLEX_PAUSE_SECONDS)
            _record(**_context.get(), **event, ok=False, usage=self._last_usage,
                    latency_ms=round((time.monotonic() - started) * 1000, 1), **detail)
            raise
        _record(**_context.get(), **event, ok=True, usage=self._last_usage,
                latency_ms=round((time.monotonic() - started) * 1000, 1),
                http_status=None, rate_limited=False, limit_kind=None,
                retry_after_seconds=None, error=None)
        return response

    def _generate_once(
        self, providers, failures, prompt, response_mime_type, max_retries,
        base_delay, request_timeout, groq_completion_limit,
    ) -> dict:
        """One pass through the provider chain; each failed attempt is added to `failures`."""
        started_at = time.time()
        print(f"[LLMClient] Starting generation with providers: {providers}")
        
        for provider in providers:
            if provider == "groq" and self.groq_client is None:
                continue
            if provider == "gemini" and self.gemini_client is None:
                continue
            model_name = self.models[provider]
            print(f"[LLMClient] Trying provider: {provider}, model: {model_name}")
            
            for attempt in range(max_retries):
                started = time.monotonic()
                self._last_usage = None
                try:
                    print(f"[LLMClient] Attempt {attempt + 1}/{max_retries} for {provider}")

                    if provider == "groq":
                        response = self._call_groq(prompt, model_name, request_timeout, groq_completion_limit)
                    elif provider == "ollama":
                        response = self._call_ollama(prompt, model_name, request_timeout)
                    else:
                        response = self._call_gemini(prompt, model_name, response_mime_type, request_timeout)

                    print(f"[LLMClient] Success with {provider}!")
                    _record(**_context.get(), provider=provider, model=model_name,
                            attempt=attempt + 1, ok=True, started_at=started_at,
                            latency_ms=round((time.monotonic() - started) * 1000, 1),
                            timeout_seconds=request_timeout, usage=self._last_usage,
                            http_status=None, rate_limited=False, limit_kind=None,
                            retry_after_seconds=None, error=None)
                    return response

                except Exception as e:
                    detail = classify_error(e)
                    failures.append(detail)
                    _record(**_context.get(), provider=provider, model=model_name,
                            attempt=attempt + 1, ok=False, started_at=started_at,
                            latency_ms=round((time.monotonic() - started) * 1000, 1),
                            timeout_seconds=request_timeout, usage=self._last_usage, **detail)
                    print(f"[LLMClient] {provider} attempt {attempt + 1} failed: {detail['error'][:200]}")

                    if detail["limit_kind"] in DAILY_LIMITS:
                        # Out for the day: another attempt here only delays the fallback.
                        print(f"[LLMClient] {provider} hit its {detail['limit_kind']} limit, trying next provider...")
                        break
                    if attempt < max_retries - 1:
                        # Bounded backoff with jitter, obeying the provider's retry-after.
                        delay = backoff_delay(attempt, base_delay, detail["retry_after_seconds"])
                        print(f"[LLMClient] Retrying in {delay:.1f} seconds"
                              + (f" ({detail['limit_kind']} limit)" if detail["limit_kind"] else ""))
                        time.sleep(delay)
                    else:
                        print(f"[LLMClient] {provider} failed after {max_retries} attempts, trying next provider...")
                        break
        
        print(f"[LLMClient] All providers failed!")
        raise ProvidersUnavailable(f"All providers failed after {max_retries} attempts each")

    def _call_groq(
        self, prompt: str, model: str, timeout: float | None = None,
        completion_limit: int | None = None,
    ) -> dict:
        """Call Groq API"""
        if self.groq_client is None:
            raise RuntimeError("Groq is not configured")
        client = self.groq_client
        if timeout is not None:
            client = client.with_options(timeout=timeout, max_retries=0)
        completion_options = {}
        if completion_limit is not None:
            completion_options["max_completion_tokens"] = completion_limit
            if model.startswith("openai/gpt-oss-"):
                completion_options["reasoning_effort"] = "low"
        response = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": "You are a helpful assistant. Return ONLY valid JSON."},
                {"role": "user", "content": prompt}
            ],
            temperature=0.1,
            response_format={"type": "json_object"},
            **completion_options,
        )
        
        self._last_usage = usage_from(getattr(response, "usage", None), (
            "prompt_tokens", "completion_tokens", "total_tokens"))
        content = response.choices[0].message.content
        return json.loads(content)

    def _call_gemini(
        self, prompt: str, model: str, response_mime_type: str, timeout: float | None = None,
        service_tier: str | None = None,
    ) -> dict:
        """Call Gemini API"""
        if self.gemini_client is None:
            raise RuntimeError("Gemini is not configured")
        http_options = None
        if timeout is not None:
            http_options = types.HttpOptions(
                timeout=int(timeout * 1000), retry_options=types.HttpRetryOptions(attempts=1),
            )
        response = self.gemini_client.models.generate_content(
            model=model,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type=response_mime_type,
                http_options=http_options,
                service_tier=service_tier,
            ),
        )
        
        self._last_usage = usage_from(getattr(response, "usage_metadata", None), (
            "prompt_token_count", "candidates_token_count", "total_token_count"))
        return json.loads(response.text)

    def _call_ollama(self, prompt: str, model: str, timeout: float | None = None) -> dict:
        """Call Ollama API"""
        client = self.ollama_client
        if timeout is not None:
            client = OllamaClient(host="http://localhost:11434", timeout=timeout)
        response = client.chat(
            model=model,
            messages=[
                {"role": "system", "content": "You are a helpful assistant. Return ONLY valid JSON."},
                {"role": "user", "content": prompt}
            ],
            format="json"
        )
        
        content = response["message"]["content"]
        return json.loads(content)


# Global client instance
class LazyLLMClient:
    """Do not require model credentials to start non-AI API routes."""
    _client = None

    def generate_content(self, *args, **kwargs):
        if self._client is None:
            self._client = LLMClient(primary_provider="gemini", fallback_providers=["groq", "ollama"])
        return self._client.generate_content(*args, **kwargs)

    def configured_providers(self) -> list[str]:
        """The provider chain in use, for recording evaluation run configuration."""
        if self._client is None:
            self._client = LLMClient(primary_provider="gemini", fallback_providers=["groq", "ollama"])
        return [self._client.primary_provider, *self._client.fallback_providers]

    def model_for(self, provider: str) -> str | None:
        if self._client is None:
            self._client = LLMClient(primary_provider="gemini", fallback_providers=["groq", "ollama"])
        return self._client.models.get(provider)


llm_client = LazyLLMClient()
