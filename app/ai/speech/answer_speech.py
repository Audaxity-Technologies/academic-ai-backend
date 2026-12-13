"""The tutor's speaking voice: Gemini text-to-speech, with a choice of voices.

Why Gemini: in blind listening tests (the Artificial Analysis Speech Arena, 2026)
Google's Gemini Flash TTS ranks among the most natural-sounding voices, the project
already has a Gemini key, and it adds no dependency (`google-genai` is installed).
It also follows a short style instruction, which is how the accent choice works:
students in India can hear an Indian-English tutor rather than an American one.

Answers are spoken a sentence group at a time; the browser fetches the next part
while the current one plays. Synthesised parts are kept in a small in-memory cache
(repeat "Listen" is free) and never written to disk. Nothing the student says is
involved here: this only turns the tutor's own answer into sound.

If Gemini is not configured or fails, the route reports it and the browser falls
back to its own voices.
"""
import hashlib
import io
import logging
import os
import threading
import wave
from collections import OrderedDict

logger = logging.getLogger(__name__)

# Measured on 2026-12-13, same key, same text, same voice:
#
#   gemini-3.8-flash-tts            5.3s  then 4.9s
#   gemini-3.8-flash-lite-tts       4.9s  then 3.7s
#   gemini-3.1-flash-tts-preview   47.6s  then 44.7s   <- what this used to be
#
# The preview model's cost is a flat ~48 seconds whatever the text: twenty
# characters took 47.5s and forty-eight took 48.0s, so it is queueing, not
# synthesis. A tutor the student waits forty-eight seconds to hear is not a
# tutor they will ask a second question. The general-availability model is the
# same voices at a tenth of the wait.
MODEL = os.getenv("GEMINI_TTS_MODEL", "gemini-3.8-flash-tts")
MAX_CHARS = 500
SAMPLE_RATE = 24000

# A curated eight of Gemini's thirty voices: clear, calm ones that suit explaining.
# Descriptions are Google's own one-word characterisations, plus pitch.
VOICES: dict[str, dict] = {
    "Sulafat": {"label": "Sulafat", "description": "Warm", "tone": "female"},
    "Kore": {"label": "Kore", "description": "Firm and clear", "tone": "female"},
    "Achird": {"label": "Achird", "description": "Friendly", "tone": "male"},
    "Charon": {"label": "Charon", "description": "Informative", "tone": "male"},
    "Aoede": {"label": "Aoede", "description": "Breezy", "tone": "female"},
    "Puck": {"label": "Puck", "description": "Upbeat", "tone": "male"},
    "Vindemiatrix": {"label": "Vindemiatrix", "description": "Gentle", "tone": "female"},
    "Iapetus": {"label": "Iapetus", "description": "Clear", "tone": "male"},
}
DEFAULT_VOICE = "Sulafat"

ACCENTS = {
    "indian": "Indian English",
    "american": "American English",
    "british": "British English",
}
DEFAULT_ACCENT = "indian"

_cache: "OrderedDict[str, bytes]" = OrderedDict()
_cache_lock = threading.Lock()
_CACHE_SIZE = 64
_client = None
_client_lock = threading.Lock()

# Each synthesis is a fresh HTTPS request; reusing one client keeps the
# connection pool and its TLS session rather than paying for a new handshake
# inside the gap the student is listening to.


class SpeechUnavailable(Exception):
    pass


def available() -> bool:
    return bool(os.getenv("GEMINI_API_KEY"))


def _get_client():
    global _client
    with _client_lock:
        if _client is None:
            from google import genai

            _client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
        return _client


def _wav(pcm: bytes) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(SAMPLE_RATE)
        out.writeframes(pcm)
    return buffer.getvalue()


def synthesize(text: str, voice: str = DEFAULT_VOICE, accent: str = DEFAULT_ACCENT) -> bytes:
    """Speak one part of an answer; returns WAV bytes (24 kHz mono)."""
    text = " ".join(text.split())[:MAX_CHARS]
    if not text:
        raise ValueError("Nothing to say")
    voice = voice if voice in VOICES else DEFAULT_VOICE
    accent = accent if accent in ACCENTS else DEFAULT_ACCENT
    if not available():
        raise SpeechUnavailable("Natural voices are not configured")

    key = hashlib.sha256(f"{MODEL}|{voice}|{accent}|{text}".encode()).hexdigest()
    with _cache_lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]

    from google.genai import types

    instruction = (f"Read this aloud as a friendly, clear university tutor with a natural "
                   f"{ACCENTS[accent]} accent, at an easy explaining pace:")
    try:
        response = _get_client().models.generate_content(
            model=MODEL,
            contents=f"{instruction}\n{text}",
            config=types.GenerateContentConfig(
                response_modalities=["AUDIO"],
                speech_config=types.SpeechConfig(voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice))),
            ),
        )
        pcm = response.candidates[0].content.parts[0].inline_data.data
    except Exception as exc:
        logger.warning("Tutor speech failed (%s)", type(exc).__name__)
        raise SpeechUnavailable("The natural voice is unavailable just now") from exc
    if not pcm:
        raise SpeechUnavailable("The natural voice returned no audio")

    audio = _wav(pcm)
    with _cache_lock:
        _cache[key] = audio
        while len(_cache) > _CACHE_SIZE:
            _cache.popitem(last=False)
    return audio
