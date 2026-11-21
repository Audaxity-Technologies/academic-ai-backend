"""The lecture's voice, synthesised once and cached.

Why this exists at all: the browser's own `SpeechSynthesis` is free, offline and needs no
key, but it speaks with whatever voices the operating system happens to have, and on most
Windows machines those are formant voices from a decade ago. For a thing a student is
meant to *listen to* for several minutes, that is the weakest part of the whole feature.

The design follows from one fact about lectures: **a script is written once and replayed
many times.** So audio is synthesised per beat and cached on disk, keyed by the exact text
and voice. A note lectured a thousand times costs one synthesis, not a thousand — which is
what makes a local model affordable where a per-character hosted API would not be.

## Why Kokoro

Chosen on licence first, quality second. Kokoro-82M is Apache 2.0 *including its weights*,
which is the part that matters: two of the most-recommended open models — XTTS-v2 under the
Coqui Public Model License, and F5-TTS under CC-BY-NC-4.0 — are **non-commercial**, so they
cannot ship in a product that charges institutions. At 82M parameters Kokoro also runs on
CPU, which means no GPU bill per lecture.

## The accent trade-off, stated plainly

Kokoro has no Indian-English voice. Its English voices are American and British. A Windows
machine with Microsoft Heera or Ravi has a *better accent* for an Indian classroom than
Kokoro does, even though Kokoro is the more natural-sounding model. That is a real
trade-off and it is surfaced to the student rather than decided for them: the browser voice
stays the default for Indian English, and Kokoro covers Hindi and the other languages where
it is clearly better than whatever the OS has.

Nothing here is required. With no engine installed, every route reports the voice as
unavailable and the frontend keeps using the browser's own speech.
"""
import hashlib
import logging
import re
import threading
from dataclasses import dataclass
from pathlib import Path

from app.core.config import settings

logger = logging.getLogger(__name__)

# Kokoro's own language codes, which are single letters rather than BCP-47 tags.
KOKORO_LANGUAGES = {
    "en-US": "a",
    "en-GB": "b",
    "es": "e",
    "fr": "f",
    "hi": "h",
    "it": "i",
    "pt-BR": "p",
    "ja": "j",
    "zh": "z",
}

# A sensible default voice per language. Kokoro ships 54; these are the ones whose
# quality grades are highest in its own voice list.
KOKORO_VOICES = {
    "a": "af_heart",
    "b": "bf_emma",
    "e": "ef_dora",
    "f": "ff_siwis",
    "h": "hf_alpha",
    "i": "if_sara",
    "p": "pf_dora",
    "j": "jf_alpha",
    "z": "zf_xiaobei",
}

# Where synthesised audio is kept. Derived content: safe to delete, rebuilt on demand.
CACHE_DIR = Path(getattr(settings, "LECTURE_AUDIO_DIR", "")
                 or Path(__file__).resolve().parents[2] / "uploads" / "lecture_audio")

SAMPLE_RATE = 24000
# A beat is one or two sentences. Anything far longer is not a beat and is refused
# rather than silently truncated.
MAX_CHARS = 1200


@dataclass(frozen=True)
class VoiceOption:
    """A voice the server can actually produce audio with."""

    id: str
    label: str
    language: str
    engine: str
    # True where the accent matches the language's primary region.
    native_accent: bool


class VoiceUnavailable(RuntimeError):
    """Raised when no server-side engine can speak. Never a 500 to the caller."""


class KokoroEngine:
    """Kokoro-82M, loaded lazily and shared across requests.

    The pipeline is expensive to construct and cheap to call, so one is kept per
    language behind a lock. Loading happens on the first request for that language
    rather than at import, so a server with the package absent still starts.
    """

    name = "kokoro"

    def __init__(self) -> None:
        self._pipelines: dict[str, object] = {}
        self._lock = threading.Lock()
        self._unavailable: str | None = None

    def available(self) -> bool:
        if self._unavailable is not None:
            return False
        try:
            import importlib.util

            return (importlib.util.find_spec("kokoro") is not None
                    and importlib.util.find_spec("soundfile") is not None)
        except Exception:  # pragma: no cover - defensive
            return False

    def pipeline(self, code: str):
        with self._lock:
            found = self._pipelines.get(code)
            if found is not None:
                return found
            try:
                from kokoro import KPipeline

                # Constructing this downloads the weights on first use, so this is
                # where a missing model, a half-finished download or an offline
                # machine shows up — not at import, and not at startup.
                found = KPipeline(lang_code=code)
            except VoiceUnavailable:
                raise
            except Exception as failed:
                # The package is installed but the model cannot be loaded. That is a
                # server that cannot speak, not a server that is broken: the player
                # has a working fallback and must be told to use it, so this becomes
                # a 503 rather than a 500.
                #
                # Remembered, so every later beat fails fast instead of retrying a
                # download that already failed once, and so the voices endpoint
                # stops advertising a voice it cannot deliver.
                self._unavailable = (
                    f"The {self.name} voice model could not be loaded "
                    f"({type(failed).__name__}: {failed}). This browser's own "
                    "voices are used instead."
                )
                raise VoiceUnavailable(self._unavailable) from failed
            self._pipelines[code] = found
            return found

    def problem(self) -> str | None:
        """Why it cannot speak, when it tried to load and failed."""
        return self._unavailable

    def reset(self) -> None:
        """Forget a load failure, so a fixed install is picked up without a restart."""
        with self._lock:
            self._unavailable = None
            self._pipelines.clear()

    def synthesize(self, text: str, language: str, voice: str | None) -> bytes:
        import io

        import numpy
        import soundfile

        code = KOKORO_LANGUAGES.get(language)
        if code is None:
            raise VoiceUnavailable(f"Kokoro does not speak {language}")
        chosen = voice or KOKORO_VOICES.get(code)
        pipeline = self.pipeline(code)
        chunks = [
            audio for _, _, audio in pipeline(text, voice=chosen)
            if audio is not None
        ]
        if not chunks:
            raise VoiceUnavailable("The voice produced no audio for that line")
        samples = numpy.concatenate([numpy.asarray(chunk) for chunk in chunks])
        buffer = io.BytesIO()
        # WAV rather than MP3: no encoder dependency, and the browser plays it
        # natively. The cache makes the size difference a one-time cost on disk.
        soundfile.write(buffer, samples, SAMPLE_RATE, format="WAV", subtype="PCM_16")
        return buffer.getvalue()

    def voices(self) -> list[VoiceOption]:
        options = []
        for language, code in KOKORO_LANGUAGES.items():
            voice = KOKORO_VOICES.get(code)
            if not voice:
                continue
            options.append(VoiceOption(
                id=voice, label=f"Kokoro {voice}", language=language,
                engine=self.name,
                # Kokoro has no en-IN voice, so Indian English is never native here.
                native_accent=not language.startswith("en-") or language == "en-US",
            ))
        return options


_engine = KokoroEngine()


def engine_available() -> bool:
    return _engine.available()


def engine_problem() -> str | None:
    """Why the engine cannot speak, when it tried and failed.

    `None` means either that it works or that it was never installed; those two
    already read differently to the caller. This is for the third case, which is the
    confusing one: installed, advertised, and then unable to load its weights.
    """
    return _engine.problem()


def reset_engine() -> None:
    """Forget a load failure, so a repaired install needs no restart."""
    _engine.reset()


def server_voices() -> list[VoiceOption]:
    return _engine.voices() if _engine.available() else []


def supported_languages() -> list[str]:
    return sorted(KOKORO_LANGUAGES) if _engine.available() else []


def cache_key(text: str, language: str, voice: str | None) -> str:
    """Identity of a clip: its exact words, language and voice.

    Keyed by content rather than by beat position, so editing one beat of a lecture
    does not invalidate the audio for the others, and two notes that happen to say the
    same sentence share a clip.
    """
    digest = hashlib.sha256(
        "\u0000".join([text.strip(), language, voice or "", _engine.name]).encode("utf-8")
    ).hexdigest()
    return digest


def cached_path(key: str) -> Path:
    # Two levels of fan-out so a directory never holds a hundred thousand files.
    return CACHE_DIR / key[:2] / key[2:4] / f"{key}.wav"


def normalise(text: str) -> str:
    """Tidy a line for speech without changing what it says."""
    cleaned = " ".join(str(text or "").split())
    # Markdown occasionally survives into a beat; it should not be pronounced.
    cleaned = re.sub(r"[*_`#]+", "", cleaned)
    return cleaned


def synthesize(text: str, language: str = "en-US",
               voice: str | None = None) -> tuple[Path, bool]:
    """Return the audio for one line, synthesising it only if it is not cached.

    The boolean says whether this call had to synthesise, which the route reports so a
    slow first play is explainable rather than mysterious.
    """
    spoken = normalise(text)
    if not spoken:
        raise VoiceUnavailable("Nothing to speak")
    if len(spoken) > MAX_CHARS:
        raise VoiceUnavailable("That line is too long for one clip")
    if not _engine.available():
        raise VoiceUnavailable(
            "No server voice is installed. Install the optional `kokoro` and "
            "`soundfile` packages to enable it."
        )

    key = cache_key(spoken, language, voice)
    path = cached_path(key)
    if path.exists() and path.stat().st_size > 0:
        return path, False

    audio = _engine.synthesize(spoken, language, voice)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Written beside the target then moved, so a request that dies midway cannot
    # leave a truncated clip in the cache for every later reader.
    staging = path.with_suffix(".partial")
    staging.write_bytes(audio)
    staging.replace(path)
    return path, True


def cache_size() -> dict:
    """What the cache holds, for the operator rather than the student."""
    if not CACHE_DIR.exists():
        return {"clips": 0, "bytes": 0}
    clips = list(CACHE_DIR.rglob("*.wav"))
    return {"clips": len(clips), "bytes": sum(item.stat().st_size for item in clips)}
