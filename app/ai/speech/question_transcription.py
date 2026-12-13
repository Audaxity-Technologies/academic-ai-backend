"""Speech-to-text for a student's spoken question.

Separate from `transcription.py`, which transcribes whole lecture recordings with
timestamps: a question is a few seconds of audio and the student is waiting, so
speed matters more than segments.

Providers, tried in order:

1. Groq Whisper (`GROQ_STT_MODEL`, default `whisper-large-v3-turbo`), when
   `GROQ_API_KEY` is set. The project already sends question text to Groq for
   answers, so this adds no new provider.
2. The local faster-whisper model the lecture pipeline already uses. Slower on
   CPU, but needs no network.

Audio is held in memory, or in a temporary file for the local model, and
discarded as soon as it is transcribed. It is never stored.

To add a provider, implement `transcribe(audio, filename, language) -> str` and
add it to `_providers()`; the API and the student interface do not change.
"""
from __future__ import annotations

import logging
import os
import tempfile
import threading
from pathlib import Path
from typing import Protocol

logger = logging.getLogger(__name__)

MAX_AUDIO_BYTES = 10 * 1024 * 1024
ALLOWED_SUFFIXES = {".webm", ".ogg", ".wav", ".mp3", ".m4a", ".mp4", ".mpeg", ".mpga", ".flac"}


class TranscriptionFailed(RuntimeError):
    """No provider could turn the audio into text."""


class SpeechToText(Protocol):
    name: str

    def available(self) -> bool: ...

    def transcribe(self, audio: bytes, filename: str, language: str | None) -> str: ...


_groq_client = None
_groq_lock = threading.Lock()


def _groq():
    """One client, reused.

    A student speaking is a student waiting, and building a `Groq()` per
    question threw away the connection pool and paid for a fresh TLS handshake
    every time — about 0.2s of the gap, spent on nothing.
    """
    global _groq_client
    with _groq_lock:
        if _groq_client is None:
            from groq import Groq

            _groq_client = Groq(api_key=os.getenv("GROQ_API_KEY"), timeout=30)
        return _groq_client


class GroqWhisper:
    name = "groq-whisper"

    def __init__(self) -> None:
        self.model = os.getenv("GROQ_STT_MODEL", "whisper-large-v3-turbo")

    def available(self) -> bool:
        return bool(os.getenv("GROQ_API_KEY"))

    def transcribe(self, audio: bytes, filename: str, language: str | None) -> str:
        client = _groq()
        options = {"language": language} if language else {}
        result = client.audio.transcriptions.create(
            file=(filename, audio),
            model=self.model,
            response_format="json",
            temperature=0.0,
            **options,
        )
        return (getattr(result, "text", "") or "").strip()


class LocalWhisper:
    name = "faster-whisper"

    def available(self) -> bool:
        import importlib.util

        return importlib.util.find_spec("faster_whisper") is not None

    def transcribe(self, audio: bytes, filename: str, language: str | None) -> str:
        from app.ai.speech.transcription import get_model

        suffix = Path(filename).suffix or ".webm"
        handle = tempfile.NamedTemporaryFile(suffix=suffix, delete=False)
        try:
            handle.write(audio)
            handle.close()
            segments, _info = get_model().transcribe(handle.name, beam_size=1, language=language)
            return " ".join(segment.text.strip() for segment in segments).strip()
        finally:
            try:
                os.unlink(handle.name)
            except OSError:
                pass


def _providers() -> list[SpeechToText]:
    return [GroqWhisper(), LocalWhisper()]


def transcribe_question(audio: bytes, filename: str, language: str | None = "en") -> dict:
    """Return `{"text": ..., "provider": ...}` or raise TranscriptionFailed."""
    last_error: Exception | None = None
    for provider in _providers():
        if not provider.available():
            continue
        try:
            text = provider.transcribe(audio, filename, language)
        except Exception as exc:  # try the next provider
            last_error = exc
            logger.warning("Question transcription failed with %s (%s)",
                           provider.name, type(exc).__name__)
            continue
        return {"text": text, "provider": provider.name}
    raise TranscriptionFailed("No speech recogniser is available") from last_error
