from app.ai.llm.prompts import LECTURE_NOTES_PROMPT
from app.ai.llm.llm_client import ProvidersUnavailable, llm_client
from app.ai.llm.merge_notes import merge_notes
import json
from app.ai.notes.interactive import sanitise_sections
from app.schemas.note import NoteContent


def generate_notes(transcript: str) -> dict:
    """Generate notes from a transcript chunk."""
    prompt = LECTURE_NOTES_PROMPT.replace("<<<TRANSCRIPT>>>", transcript)

    try:
        notes = llm_client.generate_content(
            prompt=prompt,
            response_mime_type="application/json",
            max_retries=3,
            base_delay=2.0,
            rate_limit_waits=3,
            # Students learn from these. With every good model out, the lecture fails
            # with a reason and a retry button rather than being written by a weak one.
            local_fallback=False,
        )
        if isinstance(notes, dict):
            sanitise_sections(notes.get("sections"))
        return NoteContent.model_validate(notes).model_dump()
    except json.JSONDecodeError as e:
        print(f"[NOTES] JSON parsing failed: {e}")
        print(f"[NOTES] This may indicate the LLM returned malformed JSON")
        raise
    except Exception as e:
        print(f"[NOTES] Error generating notes: {type(e).__name__}: {e}")
        raise


def generate_notes_from_transcript(transcript: str, chunks: list[str]) -> dict:
    """
    Generate notes from a full transcript, handling chunking logic.
    
    If chunks is a single element (below threshold), generate notes directly.
    If multiple chunks, generate per-chunk notes then merge.
    """
    if len(chunks) == 1:
        print(f"[NOTES] Single chunk detected, generating notes directly")
        return generate_notes(chunks[0])
    
    print(f"[NOTES] Multiple chunks detected ({len(chunks)}), generating per-chunk notes")
    chunk_notes = []
    
    for i, chunk in enumerate(chunks):
        print(f"[NOTES] Processing chunk {i+1}/{len(chunks)}")
        try:
            notes = generate_notes(chunk)
            chunk_notes.append(notes)
        except ProvidersUnavailable:
            raise  # Said to the teacher as "try again later", not as a bad transcript.
        except Exception as e:
            print(f"[NOTES] Failed to generate notes for chunk {i+1}: {e}")
            raise RuntimeError(
                f"Notes generation failed for chunk {i+1}/{len(chunks)}. "
                "Aborting to prevent incomplete lecture notes."
            ) from e
    print(f"[NOTES] Merging {len(chunk_notes)} chunk notes")
    return NoteContent.model_validate(merge_notes(chunk_notes)).model_dump()
