"""Lecture transcription on Groq's hosted Whisper, for hosts that cannot hold the model.

The local path (`transcription.py`) loads faster-whisper, which with its runtime is
more memory than a free instance has. This module does the same job by sending the
audio to Groq, and returns the same shape: language, the full transcript, and
segments with timestamps measured from the start of the recording.

How a recording gets there:

1. PyAV decodes whatever was uploaded (WebM from the browser recorder, MP3, M4A,
   the sound track of an MP4) and resamples it to 16 kHz mono, which is what
   Whisper works at anyway. Nothing is lost that the model would have used.
2. The audio is cut into pieces of about eight minutes and each is sent as a WAV.
   Groq's free tier takes files up to 25 MB; eight minutes of 16 kHz 16-bit mono is
   15.4 MB. WAV rather than a compressed format because it needs no encoder, so
   there is nothing about the host's codecs that can fail.
3. Each cut is placed at the quietest moment of the last twenty seconds before the
   limit, so a piece ends in a pause between words rather than in the middle of one.
4. Decoding streams: only the piece being built is held in memory, never the hour.

The planned syllabus topics go in Whisper's prompt, the hosted equivalent of the
`hotwords` the local model takes, so "BFS" is still heard as BFS.
"""
from __future__ import annotations

import io
import logging
import os
import threading
import wave
from array import array

from app.ai.speech.transcription import topic_hint
from app.core.config import settings

logger = logging.getLogger(__name__)

RATE = 16_000
PIECE_SECONDS = 8 * 60
SEARCH_SECONDS = 20          # where in a piece's tail to look for a pause
WINDOW_SAMPLES = RATE // 10  # 100 ms, the unit a pause is measured in
MAX_UPLOAD_BYTES = 24 * 1024 * 1024

# Whisper's verbose output names the language in full; the local model, and the rest
# of this codebase, use the two-letter code.
LANGUAGE_CODES = {
    "english": "en", "hindi": "hi", "bengali": "bn", "tamil": "ta", "telugu": "te",
    "marathi": "mr", "gujarati": "gu", "kannada": "kn", "malayalam": "ml",
    "punjabi": "pa", "urdu": "ur",
}


class CloudTranscriptionUnavailable(RuntimeError):
    """No key for the hosted recogniser is configured on this host."""


_client = None
_client_lock = threading.Lock()


def _groq():
    global _client
    with _client_lock:
        if _client is None:
            from groq import Groq

            # A piece is 15 MB going up and a few seconds of work: two minutes is
            # generous, and the retries absorb a brief rate-limit wait.
            _client = Groq(api_key=os.getenv("GROQ_API_KEY"), timeout=120, max_retries=4)
        return _client


def available() -> bool:
    return bool(os.getenv("GROQ_API_KEY"))


def _quietest_cut(pcm: array, start: int, end: int) -> int:
    """The sample index of the quietest 100 ms between `start` and `end`."""
    best, best_energy = end, None
    for window in range(start, end - WINDOW_SAMPLES + 1, WINDOW_SAMPLES):
        energy = sum(abs(sample) for sample in pcm[window:window + WINDOW_SAMPLES])
        if best_energy is None or energy < best_energy:
            best, best_energy = window + WINDOW_SAMPLES // 2, energy
    return best


def pieces(file_path: str, piece_seconds: int = PIECE_SECONDS):
    """Yield `(offset_seconds, pcm)` for each piece of the recording, in order."""
    import av

    limit = piece_seconds * RATE
    search = min(SEARCH_SECONDS * RATE, limit // 2)
    buffer = array("h")
    consumed = 0  # samples already yielded, to timestamp the next piece

    with av.open(file_path) as container:
        if not container.streams.audio:
            raise ValueError("The recording has no sound track")
        stream = container.streams.audio[0]
        resampler = av.AudioResampler(format="s16", layout="mono", rate=RATE)

        def take(frames):
            for frame in frames:
                buffer.frombytes(bytes(frame.planes[0])[: frame.samples * 2])

        for frame in container.decode(stream):
            take(resampler.resample(frame))
            while len(buffer) >= limit:
                cut = _quietest_cut(buffer, limit - search, limit)
                yield consumed / RATE, buffer[:cut]
                consumed += cut
                del buffer[:cut]
        take(resampler.resample(None))

    if len(buffer) >= WINDOW_SAMPLES:
        yield consumed / RATE, buffer


def _wav(pcm: array) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(RATE)
        handle.writeframes(pcm.tobytes())
    return out.getvalue()


def _as_dict(result) -> dict:
    if isinstance(result, dict):
        return result
    if hasattr(result, "model_dump"):
        return result.model_dump()
    return dict(result)


def transcribe_audio(file_path: str, topic_hints: list[str] | None = None) -> dict:
    if not available():
        raise CloudTranscriptionUnavailable(
            "Lecture transcription is set to Groq, but GROQ_API_KEY is not set here.")

    hint = topic_hint(topic_hints)
    client = _groq()
    language = None
    segments: list[dict] = []

    for number, (offset, pcm) in enumerate(pieces(file_path), start=1):
        body = _wav(pcm)
        if len(body) > MAX_UPLOAD_BYTES:  # cannot happen at the sizes above
            raise ValueError("A piece of the recording is larger than the upload limit")
        options = {"prompt": hint} if hint else {}
        result = _as_dict(client.audio.transcriptions.create(
            file=(f"piece-{number}.wav", body),
            model=settings.GROQ_LECTURE_STT_MODEL,
            response_format="verbose_json",
            timestamp_granularities=["segment"],
            temperature=0.0,
            **options,
        ))
        if language is None and result.get("language"):
            name = str(result["language"]).strip().lower()
            language = LANGUAGE_CODES.get(name, name)
        for segment in result.get("segments") or []:
            text = (segment.get("text") or "").strip()
            if not text:
                continue
            segments.append({
                "text": text,
                "start": round(offset + float(segment.get("start") or 0.0), 2),
                "end": round(offset + float(segment.get("end") or 0.0), 2),
            })
        logger.info("Transcribed piece %d (from %.0f s) with %s", number, offset,
                    settings.GROQ_LECTURE_STT_MODEL)

    return {
        "language": language,
        "transcript": " ".join(segment["text"] for segment in segments),
        "segments": segments,
    }
