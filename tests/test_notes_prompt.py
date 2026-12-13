"""The notes must not teach what the instructor did not.

A real two-minute class — 113 spoken words about greedy algorithms — produced
267 words of notes carrying the greedy-choice property, optimal substructure,
the coin-change problem, the activity-selection problem, a complexity claim and
a list of misconceptions. None of it was in the transcript, and the notes
attributed two of the invented points to the instructor by name.

The cause was in the prompt rather than the model: one rule said "do not add
information that is not supported by the transcript" and another demanded
"typically 150-300 words per section". A 113-word transcript cannot fill
150-300 words per section honestly, so the model filled them dishonestly.

These tests pin the sentences that resolved that conflict. They are about
wording, which is unusual for a test — but the wording *is* the behaviour here,
and it was a quiet edit to one line that broke it.
"""
import os

if os.getenv("AUDAXITY_DATABASE_INTEGRATION") != "1":
    os.environ.setdefault("DATABASE_URL",
                          "postgresql+psycopg://test:test@localhost/audaxity_test_unused")
os.environ["JWT_SECRET_KEY"] = "audaxity-test-only-not-a-real-secret"

import re

from app.ai.llm.merge_notes import MERGE_NOTES_PROMPT
from app.ai.llm.prompts import LECTURE_NOTES_PROMPT


def _flat(prompt: str) -> str:
    """The prompt is wrapped for reading; a rule must not depend on where it wraps."""
    return re.sub(r"\s+", " ", prompt)


def test_no_length_target_survives_anywhere_in_the_prompt():
    """A word count is a quota, and a quota on a thin class is filled by invention."""
    prompt = _flat(LECTURE_NOTES_PROMPT).lower()
    assert "150-300" not in prompt
    assert "words per section" not in prompt
    assert "a short class makes short notes" in prompt


def test_the_governing_rule_is_stated_as_governing():
    prompt = _flat(LECTURE_NOTES_PROMPT)
    assert "OVERRIDES EVERY OTHER RULE" in prompt
    assert "Write up what was taught. Never teach what was not." in prompt


def test_the_prompt_names_the_kinds_of_invention_that_happened():
    """Each line here is something the real failure actually produced."""
    prompt = _flat(LECTURE_NOTES_PROMPT).lower()
    for forbidden in [
        "a named concept, property, theorem or law the instructor did not name",
        "an example, problem or application the instructor did not mention",
        "a complexity, bound, figure or date the instructor did not give",
        "a pitfall, misconception or exam tip the instructor did not raise",
    ]:
        assert forbidden in prompt, forbidden


def test_emphasis_is_the_instructors_word_not_the_models_judgement():
    """The invented emphasis was the worst of it: it carried their name."""
    prompt = _flat(LECTURE_NOTES_PROMPT)
    assert "not your judgement of what matters" in prompt
    assert "An empty list is the common and correct" in prompt


def test_an_unteachable_class_may_return_nothing():
    """Saying so beats padding, and the pipeline already treats it as a failure."""
    prompt = _flat(LECTURE_NOTES_PROMPT).lower()
    assert 'return an empty "sections" list' in prompt
    assert "that is a correct answer, not a failure" in prompt


def test_the_merge_step_also_refuses_to_fill_gaps():
    """A chunked lecture passes through a second model call, which must agree."""
    assert "Never invent information to fill gaps." in _flat(MERGE_NOTES_PROMPT)
