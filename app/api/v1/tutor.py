"""The student's AI tutor: lecture-aware conversations, text or voice."""
import logging
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.orm import Session

from app.ai.speech import answer_speech
from app.ai.speech.question_transcription import (
    ALLOWED_SUFFIXES, MAX_AUDIO_BYTES, TranscriptionFailed, transcribe_question,
)
from app.database.dependencies.auth import get_current_user
from app.database.dependencies.database import get_db
from app.models.user import User
from app.schemas.conversation import ConversationMessageResponse, ConversationThreadResponse
from app.schemas.tutor import (
    TranscriptionResponse, TutorContext, TutorConversation, TutorConversationCreate,
    TutorQuestion, TutorSpeechRequest, TutorVoices,
)
from app.services.tutor_service import TutorService
from app.core.ai_allowance import spend_ai_allowance

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/tutor", tags=["AI tutor"])

MIME_SUFFIX = {"audio/webm": ".webm", "audio/ogg": ".ogg", "audio/wav": ".wav",
               "audio/x-wav": ".wav", "audio/mpeg": ".mp3", "audio/mp4": ".m4a",
               "audio/x-m4a": ".m4a", "audio/flac": ".flac"}


@router.get("/courses/{course_id}", response_model=TutorContext)
def course_context(course_id: UUID, db: Session = Depends(get_db),
                   user: User = Depends(get_current_user)):
    return TutorService(db).context(user, course_id)


@router.get("/conversations", response_model=list[ConversationThreadResponse])
def list_conversations(course_id: UUID, db: Session = Depends(get_db),
                       user: User = Depends(get_current_user)):
    return TutorService(db).list(user, course_id)


@router.post("/conversations", response_model=ConversationThreadResponse, status_code=201)
def start_conversation(body: TutorConversationCreate, db: Session = Depends(get_db),
                       user: User = Depends(get_current_user)):
    return TutorService(db).start(user, body.course_id, body.lecture_id)


@router.get("/conversations/{thread_id}", response_model=TutorConversation)
def get_conversation(thread_id: UUID, db: Session = Depends(get_db),
                     user: User = Depends(get_current_user)):
    service = TutorService(db)
    thread = service.get(user, thread_id)
    return TutorConversation(
        **ConversationThreadResponse.model_validate(thread).model_dump(),
        messages=service.messages(thread),
    )


@router.post("/conversations/{thread_id}/messages", dependencies=[Depends(spend_ai_allowance)], response_model=ConversationMessageResponse)
def ask(thread_id: UUID, body: TutorQuestion, db: Session = Depends(get_db),
        user: User = Depends(get_current_user)):
    return TutorService(db).ask(
        user, thread_id, body.content, level=body.level, input_mode=body.input_mode,
        selection=body.selection.model_dump(mode="json") if body.selection else None,
        conversation=body.conversation,
    )


@router.delete("/conversations/{thread_id}", status_code=204)
def delete_conversation(thread_id: UUID, db: Session = Depends(get_db),
                        user: User = Depends(get_current_user)):
    TutorService(db).delete(user, thread_id)


@router.post("/transcribe", dependencies=[Depends(spend_ai_allowance)], response_model=TranscriptionResponse)
async def transcribe(audio: UploadFile = File(...), user: User = Depends(get_current_user)):
    """Turn a spoken question into text. The audio is not stored."""
    suffix = Path(audio.filename or "").suffix.lower()
    content_type = (audio.content_type or "").split(";")[0].strip().lower()
    if suffix not in ALLOWED_SUFFIXES:
        suffix = MIME_SUFFIX.get(content_type, "")
    if suffix not in ALLOWED_SUFFIXES:
        raise HTTPException(415, "Send the recording as WebM, Ogg, WAV, MP3 or M4A audio")
    data = await audio.read(MAX_AUDIO_BYTES + 1)
    if len(data) > MAX_AUDIO_BYTES:
        raise HTTPException(413, "That recording is too long. Keep a question under a minute.")
    if len(data) < 800:
        raise HTTPException(422, "The recording was empty. Hold the microphone button and speak.")
    try:
        result = await run_in_threadpool(transcribe_question, data, f"question{suffix}")
    except TranscriptionFailed as exc:
        raise HTTPException(503, "Speech recognition is unavailable right now. Type your question instead.") from exc
    text = result["text"].strip()
    if not text:
        raise HTTPException(422, "We couldn't hear a question in that recording. Try again a little closer to the microphone.")
    return TranscriptionResponse(text=text[:2000])


@router.get("/voices", response_model=TutorVoices)
def voices(user: User = Depends(get_current_user)):
    """The natural voices on offer, and whether they can be used at all."""
    return {
        "available": answer_speech.available(),
        "default_voice": answer_speech.DEFAULT_VOICE,
        "default_accent": answer_speech.DEFAULT_ACCENT,
        "voices": [{"id": key, **value} for key, value in answer_speech.VOICES.items()],
        "accents": [{"id": key, "label": value} for key, value in answer_speech.ACCENTS.items()],
    }


@router.post("/speech", dependencies=[Depends(spend_ai_allowance)], response_class=Response,
             responses={200: {"content": {"audio/wav": {}}}})
def speech(body: TutorSpeechRequest, user: User = Depends(get_current_user)):
    """One part of a tutor answer, spoken in the chosen natural voice (WAV)."""
    try:
        audio = answer_speech.synthesize(body.text, body.voice, body.accent)
    except ValueError:
        raise HTTPException(422, "Nothing to say")
    except answer_speech.SpeechUnavailable as exc:
        raise HTTPException(503, str(exc))
    return Response(audio, media_type="audio/wav", headers={"Cache-Control": "private, max-age=3600"})
