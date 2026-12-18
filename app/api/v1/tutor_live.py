"""The live voice tutor: one socket, audio both ways.

The protocol, deliberately small:

**The browser opens the socket and sends one JSON frame first**, carrying its
access token and the course. A browser cannot set an Authorization header on a
WebSocket, and a token in the query string is written into every access log and
proxy trace on the way — so it is sent as the first frame instead, and nothing
else is accepted until it has been checked.

Afterwards:

* **browser → server**: binary frames of 16 kHz mono PCM, as it is spoken. A
  JSON frame `{"type": "done"}` ends the session politely.
* **server → browser**: binary frames of 24 kHz mono PCM to play, and JSON
  frames for everything else — `ready`, `transcript` (both sides, so the
  conversation can be read as well as heard), `interrupted` when the student
  talks over the tutor, `turn_complete`, and `error`.

Transcripts are relayed because a voice conversation that leaves no text behind
cannot be revised from, and because a student in a noisy room needs to see what
was heard.
"""
from __future__ import annotations

import asyncio
import json
import logging
from uuid import UUID

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy.orm import Session

from app.ai.speech.answer_speech import ACCENTS, DEFAULT_ACCENT, DEFAULT_VOICE, VOICES
from app.core import features
from app.database.dependencies.auth import authenticate_token
from app.database.session import SessionLocal
from app.services.course_service import CourseService
from app.services.tutor_live import (
    ASK,
    IDLE_SECONDS,
    MAX_SESSION_SECONDS,
    MODEL,
    MODES,
    TEACH,
    AlreadyTalking,
    build_briefing,
    claim_session,
    live_available,
    release_session,
    system_instruction,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/tutor", tags=["Tutor"])

# Close codes. 1008 is "policy violation", which is what a browser gets for a
# bad token or a course that is not theirs; the reason text says which.
POLICY = 1008
UNAVAILABLE = 1011

HANDSHAKE_SECONDS = 10


@router.websocket("/live")
async def live_tutor(socket: WebSocket) -> None:
    await socket.accept()
    claim: str | None = None
    db: Session | None = None
    try:
        opening = await asyncio.wait_for(socket.receive_text(), HANDSHAKE_SECONDS)
        request = json.loads(opening)
    except (asyncio.TimeoutError, json.JSONDecodeError, WebSocketDisconnect):
        await socket.close(POLICY, "Expected a JSON opening frame")
        return

    try:
        db = SessionLocal()
        user = authenticate_token(db, str(request.get("token") or ""))
        course_id = UUID(str(request.get("course_id")))
        course = CourseService(db).get_course_for_user(course_id, user)
        # The HTTP gate in router.py cannot reach a WebSocket, which authenticates
        # here rather than through get_current_user.
        if not features.features_for_user(db, user).get("ai_tutor", True):
            await socket.close(POLICY, "Your institution has turned off the AI tutor")
            db.close()
            return
        # Two sessions a student wants, and the difference is what is briefed:
        # today's class on the afternoon of that class, or the whole subject so
        # far when an examination is coming.
        lecture = request.get("lecture_id")
        lecture_id = UUID(str(lecture)) if lecture else None
        briefing = build_briefing(db, course_id, user, lecture_id)
    except Exception as exc:
        # Deliberately one message for every reason: a bad token, a course that
        # is not yours and a course that does not exist are indistinguishable
        # from outside, exactly as they are over HTTP.
        logger.info("Live tutor refused (%s)", type(exc).__name__)
        if db is not None:
            db.close()
        await socket.close(POLICY, "This conversation could not be started")
        return

    if not live_available():
        db.close()
        await socket.close(UNAVAILABLE, "The live tutor is not configured")
        return

    if briefing.empty:
        db.close()
        await socket.close(
            POLICY,
            "There are no approved notes to talk about yet. Ask your teacher "
            "to publish a class first.")
        return

    try:
        claim = claim_session(user.id)
    except AlreadyTalking as exc:
        db.close()
        await socket.close(POLICY, str(exc))
        return

    mode = str(request.get("mode") or ASK)
    mode = mode if mode in MODES else ASK
    voice = str(request.get("voice") or DEFAULT_VOICE)
    voice = voice if voice in VOICES else DEFAULT_VOICE
    accent = str(request.get("accent") or DEFAULT_ACCENT)
    accent = accent if accent in ACCENTS else DEFAULT_ACCENT
    course_name = course.name
    db.close()
    db = None

    try:
        await _converse(socket, briefing, voice, accent, course_name, mode)
    except WebSocketDisconnect:
        pass
    except Exception:
        logger.exception("Live tutor session failed")
        try:
            await socket.send_text(json.dumps({
                "type": "error",
                "message": "The live tutor stopped unexpectedly. "
                           "You can still type your question.",
            }))
            await socket.close(UNAVAILABLE, "Live tutor failed")
        except Exception:
            pass
    finally:
        if claim:
            release_session(claim)
        if db is not None:
            db.close()


async def _converse(socket: WebSocket, briefing, voice: str, accent: str,
                    course_name: str, mode: str = ASK) -> None:
    """Hold one conversation, pumping audio both ways until someone stops."""
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=__import__("os").environ["GEMINI_API_KEY"])
    config = types.LiveConnectConfig(
        response_modalities=["AUDIO"],
        system_instruction=system_instruction(briefing, mode),
        speech_config=types.SpeechConfig(
            voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice))),
        # Both sides transcribed: the student sees what was heard, and the
        # conversation leaves text behind to revise from.
        input_audio_transcription=types.AudioTranscriptionConfig(),
        output_audio_transcription=types.AudioTranscriptionConfig(),
    )

    async with client.aio.live.connect(model=MODEL, config=config) as session:
        await socket.send_text(json.dumps({
            "type": "ready",
            "course": course_name,
            "mode": mode,
            "lectures": briefing.lectures,
            # Said rather than hidden: a student should know the tutor was
            # briefed on part of the course, not all of it.
            "partial": briefing.truncated,
            "max_seconds": MAX_SESSION_SECONDS,
        }))

        if mode == TEACH:
            # The student came to be taught, not to think of a question. Nudge
            # the model to open, or both sides sit in silence waiting for the
            # other — which is exactly how a revision session dies.
            await session.send_client_content(
                turns=types.Content(role="user", parts=[types.Part(
                    text="I am revising for an examination. Start teaching me "
                         "this course from the beginning.")]),
                turn_complete=True)

        stop = asyncio.Event()

        async def from_student() -> None:
            """Microphone frames up, until the student stops or goes quiet."""
            while not stop.is_set():
                try:
                    frame = await asyncio.wait_for(
                        socket.receive(), IDLE_SECONDS)
                except asyncio.TimeoutError:
                    stop.set()
                    return
                if frame.get("type") == "websocket.disconnect":
                    stop.set()
                    return
                audio = frame.get("bytes")
                if audio:
                    await session.send_realtime_input(
                        audio=types.Blob(data=audio, mime_type="audio/pcm;rate=16000"))
                    continue
                text = frame.get("text")
                if text:
                    try:
                        message = json.loads(text)
                    except json.JSONDecodeError:
                        continue
                    if message.get("type") == "done":
                        stop.set()
                        return

        async def from_tutor() -> None:
            """Whatever the model says, as it says it."""
            while not stop.is_set():
                async for reply in session.receive():
                    if stop.is_set():
                        return
                    content = reply.server_content
                    if content is None:
                        continue
                    if content.interrupted:
                        # The student talked over the answer. Tell the browser
                        # so it can stop playing immediately — the whole point
                        # of a live session is that they may cut in.
                        await socket.send_text(json.dumps({"type": "interrupted"}))
                    if content.input_transcription and content.input_transcription.text:
                        await socket.send_text(json.dumps({
                            "type": "transcript", "role": "student",
                            "text": content.input_transcription.text}))
                    if content.output_transcription and content.output_transcription.text:
                        await socket.send_text(json.dumps({
                            "type": "transcript", "role": "tutor",
                            "text": content.output_transcription.text}))
                    turn = content.model_turn
                    if turn:
                        for part in turn.parts or []:
                            data = getattr(part.inline_data, "data", None) if part.inline_data else None
                            if data:
                                await socket.send_bytes(data)
                    if content.turn_complete:
                        await socket.send_text(json.dumps({"type": "turn_complete"}))

        async def time_limit() -> None:
            await asyncio.sleep(MAX_SESSION_SECONDS)
            await socket.send_text(json.dumps({
                "type": "error",
                "message": "This voice conversation has reached its time limit. "
                           "Start another one to carry on.",
            }))
            stop.set()

        tasks = [asyncio.create_task(job())
                 for job in (from_student, from_tutor, time_limit)]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            stop.set()
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    try:
        await socket.close()
    except Exception:
        pass
