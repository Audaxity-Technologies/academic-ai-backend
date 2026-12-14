"""Audio for a lecture line, and what voices this server can actually produce.

Access is the note's own, as with the script: a student reaches audio only for a note they
could already read. The text is not taken from the request body — it is looked up in the
note's stored lecture by beat position, so this cannot be used as a free
text-to-speech service for arbitrary input.
"""
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.database.dependencies.auth import get_current_user
from app.database.dependencies.database import get_db
from app.models.user import User
from app.services.lecture_script_service import (
    DEFAULT_LANGUAGE, DEFAULT_STYLE, LANGUAGES, existing_script,
)
from app.services.lecture_voice_service import (
    VoiceUnavailable, engine_available, engine_problem, server_voices,
    supported_languages, synthesize,
)
from app.services import course_lecture_service as course_lecture
from app.services.material_access import authorize_note
from app.services.note_service import NoteService

router = APIRouter(prefix="/notes", tags=["Lecture mode"])


def readable_note(db: Session, user: User, note_id: UUID):
    note = NoteService(db).get_note(note_id)
    if note is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Note not found")
    return authorize_note(db, user, note)


def script_lines(script) -> list[str]:
    """Every spoken line of a stored lecture, in playing order.

    Shared by both kinds of lecture because the position in this list is what the
    player's `flatten` counts: opening first, then every beat of every chapter, then
    the closing. If the two ever disagreed, the audio would speak a different line
    from the one being captioned.
    """
    lines: list[str] = [script.opening]
    for chapter in script.chapters or []:
        for item in (chapter or {}).get("beats") or []:
            lines.append(str((item or {}).get("speech") or ""))
    if script.closing:
        lines.append(script.closing)
    return lines


@router.get("/lecture-voices")
def voices(user: User = Depends(get_current_user)):
    """What the server can speak, so the player knows whether to use it.

    Reports honestly when no engine is installed; the player then keeps using the
    browser's own speech rather than failing.
    """
    available = engine_available()
    problem = engine_problem()
    return {
        "available": available,
        # Three states, not two: working, never installed, or installed and unable to
        # load its weights. The third one is the one that looks like a bug, so it is
        # reported rather than left to read as "no voice here".
        "problem": problem,
        "engine": "kokoro" if available else None,
        "licence": "Apache-2.0" if available else None,
        "languages": supported_languages(),
        "voices": [
            {"id": voice.id, "label": voice.label, "language": voice.language,
             "engine": voice.engine, "native_accent": voice.native_accent}
            for voice in server_voices()
        ],
        # Said plainly so the interface can explain the choice rather than hide it.
        "note": (
            "Kokoro has no Indian-English voice, so for English the browser's own "
            "en-IN voice is usually the better accent. Kokoro is the better choice "
            "for Hindi and the other languages it speaks."
            if available else
            problem if problem else
            "No server voice is installed. The lecture uses this browser's own "
            "speech. Installing the optional `kokoro` and `soundfile` packages adds "
            "an Apache-licensed local voice."
        ),
    }


@router.get("/{note_id}/lecture/audio/{beat}")
def beat_audio(note_id: UUID, beat: int,
               style: str | None = None,
               language: str = Query(DEFAULT_LANGUAGE, min_length=2, max_length=12),
               voice: str | None = None,
               db: Session = Depends(get_db),
               user: User = Depends(get_current_user)):
    """The audio for one beat of this note's stored lecture, in that lecture's language.

    The text comes from the stored script at that position, never from the caller, so
    this speaks only what the lecture already says.

    `language` selects the script as well as the voice, and both parts matter. Reading
    it as a voice setting alone meant this looked up the default-language script and
    spoke *its* English sentences in a Hindi voice, while the player showed the Hindi
    captions it had loaded separately — a lecture that read as English over Hindi
    subtitles. The two scripts do not even have the same number of beats, so the
    captions and the audio drifted apart as well.
    """
    if language not in LANGUAGES:
        # `existing_script` quietly falls back to the default language for an unknown
        # code, which here would mean serving English audio for a language nobody
        # asked for. Refuse instead: that fallback is the bug this endpoint just had.
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            f"'{language}' is not a language lectures are written in")

    note = readable_note(db, user, note_id)
    script = existing_script(db, note.id, style or DEFAULT_STYLE, language)
    if script is None:
        # Deliberately not falling back to another language's script: speaking the
        # wrong language is worse than saying there is nothing to speak, and the
        # player handles a 404 by leaving that beat silent rather than lying.
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            f"No lecture has been written for these notes in {language}")

    lines = script_lines(script)
    if beat < 0 or beat >= len(lines):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such beat in this lecture")

    try:
        path, synthesised = synthesize(lines[beat], language=language, voice=voice)
    except VoiceUnavailable as unavailable:
        # Not a server error: the server simply cannot speak, and the player has a
        # working fallback. 503 says "try the other way", which is what it means.
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE,
                            str(unavailable)) from unavailable

    return FileResponse(
        path, media_type="audio/wav",
        headers={
            # Cached by content hash, so it can be cached hard by the browser too.
            "Cache-Control": "private, max-age=86400",
            "X-Synthesised-Now": "true" if synthesised else "false",
        },
    )


@router.get("/{note_id}/course-lecture/audio/{beat}")
def course_beat_audio(note_id: UUID, beat: int,
                      scope: str = "module",
                      target_minutes: int = 30,
                      style: str | None = None,
                      language: str = Query(DEFAULT_LANGUAGE, min_length=2,
                                            max_length=12),
                      voice: str | None = None,
                      db: Session = Depends(get_db),
                      user: User = Depends(get_current_user)):
    """One beat of a lecture that spans several notes.

    The same rule as the per-note route, for the same reason: the text is looked up in
    the stored script by position and never taken from the caller, so this cannot be
    used as a free text-to-speech service. Access is still the starting note's own.

    The scope and the length are part of which script this is, so they are part of the
    lookup. Omitting them would serve audio from whichever lecture happened to exist and
    speak lines the player is not showing.
    """
    if language not in LANGUAGES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            f"'{language}' is not a language lectures are written in")

    note = readable_note(db, user, note_id)
    scope, minutes, style, language = course_lecture.checked_request(
        scope, target_minutes, style or DEFAULT_STYLE, language)
    script = course_lecture.existing_lecture(db, note.id, scope, minutes, style,
                                             language)
    if script is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            f"No lecture has been written for this in {language}")

    lines = script_lines(script)
    if beat < 0 or beat >= len(lines):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such beat in this lecture")

    try:
        path, synthesised = synthesize(lines[beat], language=language, voice=voice)
    except VoiceUnavailable as unavailable:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE,
                            str(unavailable)) from unavailable

    return FileResponse(
        path, media_type="audio/wav",
        headers={"Cache-Control": "private, max-age=86400",
                 "X-Synthesised-Now": "true" if synthesised else "false"},
    )
