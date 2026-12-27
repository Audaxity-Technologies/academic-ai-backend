from functools import lru_cache


MODEL_SIZE = "base"

# Whisper reads hint text as prompt tokens, and its prompt holds about 224 tokens.
# Topic titles are short, so this keeps a whole class's topics well inside that.
MAX_HINT_CHARS = 400


@lru_cache(maxsize=1)
def get_model():
    from faster_whisper import WhisperModel
    return WhisperModel(MODEL_SIZE, device="cpu", compute_type="int8")


def topic_hint(topics: list[str] | None) -> str | None:
    """The syllabus topics a class planned to teach, as one hint for Whisper.

    Measured on two real lectures (AUDAXITY_LECTURE_AUDIO_TEST.md): given as
    `hotwords`, the planned topics stopped an accented "prefix" being heard as
    "reflexes" and raised "BFS"/"adjacency" recognition on a DSA lecture.
    """
    seen: set[str] = set()
    titles = []
    for topic in topics or []:
        if not isinstance(topic, str):
            continue
        title = " ".join(topic.split())
        if title and title.lower() not in seen:
            seen.add(title.lower())
            titles.append(title)
    if not titles:
        return None
    hint = "Topics covered in this lecture: "
    for title in titles:
        piece = title if hint.endswith(": ") else "; " + title
        if len(hint) + len(piece) + 1 > MAX_HINT_CHARS:
            break
        hint += piece
    return hint + "."


def local_available() -> bool:
    import importlib.util

    try:
        return importlib.util.find_spec("faster_whisper") is not None
    except (ImportError, ValueError):
        return False


def provider() -> str:
    """Who transcribes lectures on this host: "local" or "groq".

    TRANSCRIPTION_PROVIDER picks one outright. "auto" keeps the original behaviour
    wherever faster-whisper is installed, and uses Groq on a host without it.
    """
    from app.core.config import settings

    chosen = settings.TRANSCRIPTION_PROVIDER
    if chosen == "auto":
        return "local" if local_available() else "groq"
    return chosen


def transcribe_audio(file_path: str, topic_hints: list[str] | None = None) -> dict:
    if provider() == "groq":
        from app.ai.speech import cloud_transcription

        return cloud_transcription.transcribe_audio(file_path, topic_hints)
    return transcribe_audio_locally(file_path, topic_hints)


def transcribe_audio_locally(file_path: str, topic_hints: list[str] | None = None) -> dict:
    options = {"beam_size": 5}
    hint = topic_hint(topic_hints)
    if hint:
        options["hotwords"] = hint
    segments, info = get_model().transcribe(file_path, **options)

    # Preserve segments with timestamps for evidence extraction
    segments_with_timestamps = [
        {
            "text": segment.text.strip(),
            "start": segment.start,
            "end": segment.end,
        }
        for segment in segments
    ]

    return {
        "language": info.language,
        "transcript": " ".join(segment["text"] for segment in segments_with_timestamps),
        "segments": segments_with_timestamps,
    }
