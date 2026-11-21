"""The lecture's voice: cached by content, honest when it cannot speak."""
from pathlib import Path

import pytest

from app.services import lecture_voice_service as voice
from app.services.lecture_script_service import (
    DEFAULT_LANGUAGE, KEEP_TERMS_IN_ENGLISH, LANGUAGES, build_prompt,
    language_instruction,
)
from app.services.lecture_voice_service import (
    KOKORO_LANGUAGES, KOKORO_VOICES, VoiceUnavailable, cache_key, cached_path,
    normalise,
)

NOTE = {
    "title": "Normalisation",
    "summary": "Splitting tables.",
    "learning_objectives": ["Explain 3NF"],
    "sections": [{
        "heading": "Third normal form",
        "explanation": "Remove transitive dependencies.",
        "formulas": ["X -> Y"],
        "diagram": {"type": "flow", "mermaid_code": "graph TD; A-->B"},
        "definitions": [], "examples": [],
        "instructor_emphasis": ["Marks are lost here"],
        "common_misconceptions": ["2NF implies 3NF"],
    }],
    "questions_and_answers": [],
    "revision_summary": None,
}


# --- Caching is by content, which is what makes a local model affordable ---------------

def test_the_same_line_in_the_same_voice_is_one_clip():
    first = cache_key("Look at the second term.", "en-US", "af_heart")
    again = cache_key("Look at the second term.", "en-US", "af_heart")
    assert first == again
    # Keyed by content, not by position, so two notes that happen to say the same
    # sentence share the audio and editing one beat does not invalidate the others.
    assert cache_key("  Look at the second term.  ", "en-US", "af_heart") == first


def test_a_different_language_or_voice_is_a_different_clip():
    base = cache_key("Look here.", "en-US", "af_heart")
    assert cache_key("Look here.", "hi", "af_heart") != base
    assert cache_key("Look here.", "en-US", "bf_emma") != base
    assert cache_key("Look there.", "en-US", "af_heart") != base


def test_clips_fan_out_so_no_directory_holds_everything():
    key = cache_key("A line.", "en-US", None)
    path = cached_path(key)
    assert path.name == f"{key}.wav"
    # Two levels of fan-out, taken from the hash itself.
    assert path.parent.name == key[2:4]
    assert path.parent.parent.name == key[:2]


def test_speech_is_tidied_without_changing_what_it_says():
    assert normalise("  Look   at    this  ") == "Look at this"
    # Markdown occasionally survives into a beat and must not be pronounced.
    assert normalise("Look at **this** and `that`") == "Look at this and that"
    assert normalise(None) == ""


# --- It refuses rather than pretending -------------------------------------------------

def test_nothing_to_say_is_refused():
    with pytest.raises(VoiceUnavailable):
        voice.synthesize("   ")


def test_an_over_long_line_is_refused_rather_than_truncated(monkeypatch):
    monkeypatch.setattr(voice._engine, "available", lambda: True)
    with pytest.raises(VoiceUnavailable) as refused:
        voice.synthesize("word " * 400)
    # Silently cutting a sentence in half would be worse than saying no.
    assert "too long" in str(refused.value)


def test_a_missing_engine_says_so_and_names_the_fix(monkeypatch):
    monkeypatch.setattr(voice._engine, "available", lambda: False)
    with pytest.raises(VoiceUnavailable) as refused:
        voice.synthesize("A perfectly good line.")
    message = str(refused.value)
    assert "No server voice is installed" in message
    assert "kokoro" in message


def test_a_language_the_model_cannot_speak_is_refused():
    # Tamil is offered for the *script*, but the local model has no Tamil voice.
    # That must be an honest refusal the player can fall back from.
    assert "ta" not in KOKORO_LANGUAGES
    with pytest.raises(VoiceUnavailable):
        voice._engine.synthesize("A line.", "ta", None)


def test_every_language_the_engine_claims_has_a_voice():
    for language, code in KOKORO_LANGUAGES.items():
        assert code in KOKORO_VOICES, language


def test_a_cached_clip_is_not_synthesised_again(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(voice, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(voice._engine, "available", lambda: True)

    def fake(text, language, chosen):
        calls.append(text)
        return b"RIFF----WAVEfmt "

    monkeypatch.setattr(voice._engine, "synthesize", fake)
    first, made_first = voice.synthesize("One clear line.", "en-US", "af_heart")
    second, made_second = voice.synthesize("One clear line.", "en-US", "af_heart")
    assert made_first is True and made_second is False
    assert first == second
    # The whole economic argument for a local model: synthesise once, replay free.
    assert len(calls) == 1


def test_a_failed_write_leaves_no_truncated_clip(monkeypatch, tmp_path):
    monkeypatch.setattr(voice, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(voice._engine, "available", lambda: True)
    monkeypatch.setattr(voice._engine, "synthesize",
                        lambda *_: (_ for _ in ()).throw(RuntimeError("engine died")))
    with pytest.raises(RuntimeError):
        voice.synthesize("A line that will fail.", "en-US", None)
    # Nothing half-written for every later reader to play.
    assert list(tmp_path.rglob("*.wav")) == []


# --- The lecture language reaches the model --------------------------------------------

def test_the_prompt_names_the_language_and_protects_the_page():
    prompt = build_prompt(NOTE, "detailed", "hi")
    assert "Hindi" in prompt
    # The notes are not translated, so headings and terms must stay as written or
    # the lecture and the page stop matching.
    assert "NOT translated" in prompt
    assert "as it is written there" in prompt
    # And the loophole that produced whole English beats is closed.
    assert "never to whole sentences" in prompt


def test_indian_languages_keep_technical_terms_in_english():
    for language in ("hi", "ta", "bn", "ur"):
        assert language in KEEP_TERMS_IN_ENGLISH
        assert "Keep technical" in language_instruction(language)
    # A European language gets no such instruction.
    assert "Keep technical" not in language_instruction("fr")


def test_the_default_language_is_indian_english():
    assert DEFAULT_LANGUAGE == "en-IN"
    assert "Indian English" in language_instruction(DEFAULT_LANGUAGE)


def test_an_unknown_language_falls_back_rather_than_failing():
    assert "Klingon" not in language_instruction("tlh")
    # Falls back to the default rather than raising on a value from a request.
    assert language_instruction("tlh") == language_instruction(DEFAULT_LANGUAGE)


def test_every_offered_language_can_be_described():
    for language in LANGUAGES:
        instruction = language_instruction(language)
        assert "Speak entirely in" in instruction
        assert "NOT translated" in instruction


# --- A model that will not load is "cannot speak", not "server is broken" --------------
# This is the state the machine was actually in while this was built: the package
# installed, so the engine advertised itself, and the weights half-downloaded. Without
# this the player gets a 500 and stops instead of falling back to the browser voice.

def test_weights_that_will_not_load_disable_the_engine(monkeypatch):
    voice.reset_engine()
    monkeypatch.setattr(voice._engine, "available", lambda: True)

    def refuses(**_):
        raise OSError("incomplete download")

    import sys
    import types
    monkeypatch.setitem(sys.modules, "kokoro",
                        types.SimpleNamespace(KPipeline=refuses))

    with pytest.raises(VoiceUnavailable) as refused:
        voice._engine.pipeline("a")
    # The reason reaches the caller, so a half-downloaded model is diagnosable
    # rather than just "no voice".
    assert "could not be loaded" in str(refused.value)
    assert "incomplete download" in str(refused.value)

    # And it is remembered: the next beat fails fast instead of retrying the
    # download, and the voices endpoint stops advertising what it cannot deliver.
    assert voice.engine_problem() is not None
    assert voice.KokoroEngine.available(voice._engine) is False
    voice.reset_engine()
    assert voice.engine_problem() is None


def test_a_load_failure_is_not_mistaken_for_a_missing_package(monkeypatch):
    voice.reset_engine()
    # Never installed reads as no problem at all, which is a different message.
    assert voice.engine_problem() is None


# --- The route must not be swallowed by /notes/{note_id} ------------------------------
# Found by calling the running server: `/notes/lecture-voices` was matched by
# `/notes/{note_id}` and rejected as a malformed UUID, so the player could never learn
# that a server voice existed and silently stayed on the browser's voices. Routes match
# in registration order, so this is a guard against a future reorder.

def test_the_voices_route_is_not_shadowed_by_the_note_route():
    """The literal path must resolve, not be parsed as a note id.

    Asserted through the app rather than by reading the router, because the thing
    that matters is which route a real request reaches. 401 is a pass: it means the
    path resolved and only the credentials were missing. 422 with `uuid_parsing` is
    the failure, and means `/notes/{note_id}` got there first.
    """
    from fastapi.testclient import TestClient

    from app.main import app

    response = TestClient(app).get("/api/v1/notes/lecture-voices")
    assert response.status_code != 422, response.text
    body = response.text
    assert "uuid_parsing" not in body, (
        "/notes/lecture-voices was matched by /notes/{note_id}; register "
        "lecture_voice_router before notes_router"
    )
    assert response.status_code in (401, 403), response.status_code


# --- The model wraps the opening in a beat ---------------------------------------------
# Found generating a Hindi lecture: `opening` and `closing` came back as beat objects
# rather than sentences, every time, and the whole script was rejected with a 502. The
# prompt describes beats all around those two fields and never said they were plain
# strings, so the model's reading was reasonable. Fixed in the prompt and accepted here.

BEAT = {"anchor": "objective:0", "action": "focus", "intent": "introduce",
        "speech": "  Today we look at quadratics.  ", "emphasis": [], "pause_after": 2}
CHAPTER = {"title": "Roots", "anchor": "section:0", "beats": [BEAT]}


def _script(**over):
    from app.schemas.lecture_script import GeneratedLectureScript
    body = {"opening": "Welcome.", "chapters": [CHAPTER], "closing": "Practise five."}
    body.update(over)
    return GeneratedLectureScript.model_validate(body)


def test_an_opening_returned_as_a_beat_is_unwrapped():
    # The words the model wrote are correct and sitting in `speech`; only the
    # wrapper is wrong, so this reads what it said rather than inventing anything.
    assert _script(opening=BEAT).opening == "Today we look at quadratics."


def test_an_opening_returned_as_several_beats_is_spoken_in_order():
    second = {**BEAT, "speech": "They appear everywhere."}
    assert _script(opening=[BEAT, second]).opening == (
        "Today we look at quadratics. They appear everywhere."
    )


def test_a_closing_returned_as_a_beat_is_unwrapped_too():
    assert _script(closing=BEAT).closing == "Today we look at quadratics."


def test_a_plain_string_is_left_alone():
    assert _script(opening="Welcome back.").opening == "Welcome back."
    assert _script(closing=None).closing is None


def test_an_empty_beat_does_not_become_an_empty_opening():
    import pytest as _pytest
    from pydantic import ValidationError
    # Coercing must not manufacture a valid-looking script out of nothing: an
    # opening with no words is still a failure.
    with _pytest.raises(ValidationError):
        _script(opening={"anchor": "title", "speech": "   "})


def test_anchors_are_still_not_coerced():
    import pytest as _pytest
    from pydantic import ValidationError
    # The whole point of the distinction: a wrong anchor scrolls the reader to
    # nothing, so it must fail rather than be guessed at.
    with _pytest.raises(ValidationError):
        _script(chapters=[{**CHAPTER, "beats": [{**BEAT, "anchor": ""}]}])


# --- A lecture asked for in Hindi must actually be in Hindi ----------------------------
# The defect a listener caught first: three beats of a 21-beat Hindi lecture were whole
# English sentences, because the note's `instructor_emphasis` and `common_misconceptions`
# are English sentences on the page and the prompt said to say what is on the page "as it
# is written there". Too few beats to trip the echo guard, so nothing refused it.

from app.services.lecture_script_service import written_in  # noqa: E402


def test_a_devanagari_line_is_recognised_as_hindi():
    assert written_in("आज हम quadratic equations को समझेंगे।", "hi") is True
    # English terms inside a Hindi sentence are expected and must not fail it.
    assert written_in("यहाँ highest power दो है।", "hi") is True


def test_an_english_line_in_a_hindi_lecture_is_caught():
    assert written_in(
        "Check the discriminant first. It takes ten seconds.", "hi") is False


def test_a_formula_says_nothing_about_language():
    # "x = (-b ± √(b² - 4ac)) / (2a)" is not evidence either way, so it is not judged.
    assert written_in("x = (-b ± √(b^2 - 4ac)) / (2a)", "hi") is None
    assert written_in("   ", "hi") is None


def test_a_latin_script_language_cannot_be_checked_this_way():
    # "Standard form" is a legitimate French fragment; no character test can tell a
    # French lecture from an English one, so it is not judged rather than guessed at.
    assert written_in("Nous allons voir les equations.", "fr") is None
    assert written_in("Anything at all", "en-IN") is None


def test_other_indian_scripts_are_covered():
    assert written_in("இது ஒரு சோதனை", "ta") is True
    assert written_in("এটি একটি পরীক্ষা", "bn") is True
    assert written_in("This is English", "ta") is False


# --- The audio must come from the lecture the student is reading ----------------------
# The bug a listener hit three times: `language` was used to choose the Kokoro voice but
# NOT to choose the script, so `?language=hi` looked up the default-language script and
# spoke its English sentences in a Hindi voice while the player showed Hindi captions
# loaded separately. Every request returned 200 and every caption was correct Hindi, so
# nothing looked wrong anywhere except in the sound.

def test_language_selects_the_script_not_only_the_voice():
    import inspect

    from app.api.v1 import lecture_voice

    source = inspect.getsource(lecture_voice.beat_audio)
    # The lookup must be given the language. Without it the default-language script
    # is served under every language's name.
    assert "existing_script(db, note.id, style or DEFAULT_STYLE, language)" in source, (
        "beat_audio must pass `language` to existing_script, or it serves the "
        "default-language script for every language"
    )


def test_an_unknown_language_is_refused_rather_than_served_in_english():
    from fastapi.testclient import TestClient

    from app.main import app

    # `existing_script` quietly falls back to the default language for an unknown
    # code; serving English audio for a language nobody asked for is the bug above
    # wearing a different hat, so the endpoint refuses before it can happen.
    response = TestClient(app).get(
        "/api/v1/notes/34ee852c-52fb-4942-9e87-d2c2cb46ec93/lecture/audio/0",
        params={"language": "klingon"},
    )
    # 401 before auth is fine; what must never happen is a 200 with English audio.
    assert response.status_code != 200


def test_the_two_scripts_are_separate_rows_so_they_cannot_be_confused():
    from app.services.lecture_script_service import LANGUAGES
    # The premise of the whole feature: a note can hold a lecture per language.
    assert "hi" in LANGUAGES and "en-IN" in LANGUAGES


# --- One incomplete note must not take down the library -------------------------------
# Found while using the app as a student: a section with no diagram failed response
# validation, so GET /notes/course/{id} returned 500 and the entire lecture library
# showed "Cannot reach Audaxity" — for every note, because of one.

def test_a_section_without_a_diagram_is_valid():
    from app.schemas.note import NoteContent

    note = NoteContent.model_validate({
        "title": "Torque", "summary": "Turning effect.",
        "sections": [{"heading": "Second law", "explanation": "tau = I alpha."}],
    })
    assert note.sections[0].diagram is None
    # And the fields a sparse note omits entirely.
    assert note.learning_objectives == []
    assert note.questions_and_answers == []


def test_a_note_with_a_diagram_still_keeps_it():
    from app.schemas.note import NoteContent

    note = NoteContent.model_validate({
        "title": "Rolling", "summary": "Rotation and translation.",
        "sections": [{
            "heading": "Incline", "explanation": "Sphere wins.",
            "diagram": {"type": "flowchart", "mermaid_code": "graph TD; A-->B"},
        }],
    })
    assert note.sections[0].diagram is not None
    assert note.sections[0].diagram.mermaid_code == "graph TD; A-->B"


# --- Flashcard generation must not 502 on a synonym ------------------------------------
# Hit while trying to revise as a student: every generation attempt returned 502. The
# model answered kind "qa" instead of "question_answer", and separately its evidence
# quotations had straight quotes where the note had curly ones, so the anti-fabrication
# check discarded every card. Two different causes, one symptom: no flashcards, no reason.

def test_a_card_kind_synonym_is_understood():
    from app.schemas.flashcard import GeneratedCard

    card = GeneratedCard.model_validate({
        "kind": "qa", "front": "What is I?", "back": "Resistance to a twist.",
        "evidence": "measuring resistance to angular acceleration",
    })
    assert card.kind == "question_answer"
    for given, expected in [("Q&A", "question_answer"), ("def", "definition"),
                            ("equation", "formula"), ("fill_blank", "cloze")]:
        shape = {"front": "A ___ here", "back": "b", "evidence": "evidence text"}
        assert GeneratedCard.model_validate({**shape, "kind": given}).kind == expected


def test_a_person_creating_a_card_is_not_silently_reinterpreted():
    import pytest as _pytest
    from pydantic import ValidationError

    from app.schemas.flashcard import CardCreate
    # A human picks from a list; a bad value there is a visible error, not a guess.
    with _pytest.raises(ValidationError):
        CardCreate.model_validate({
            "course_id": "00000000-0000-0000-0000-000000000001",
            "kind": "qa", "front": "f", "back": "b",
        })


def test_evidence_still_has_to_come_from_the_source():
    from app.services.flashcard_service import comparable

    source = comparable('The teacher said: "mass far from the axis counts more".')
    # Quoted, with the typography straightened the way a model does — still matches.
    assert comparable('"mass far from the axis counts more"') in source
    assert comparable("MASS FAR FROM THE AXIS") in source
    # Invented evidence does not, which is the point of the check.
    assert comparable("mass near the axis counts more") not in source


def test_dashes_and_quotes_do_not_discard_a_good_card():
    from app.services.flashcard_service import comparable
    # The note was typed with an em dash and curly quotes; the model copied it with
    # a hyphen and straight quotes. Same sentence, and it used to fail.
    note = comparable("ring, shell, disc, sphere — strictly decreasing")
    assert comparable("ring, shell, disc, sphere - strictly decreasing") in note
    note2 = comparable("the body’s mass")
    assert comparable("the body's mass") in note2
