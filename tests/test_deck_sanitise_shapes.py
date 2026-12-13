"""A deck must not be thrown away over the shape of its JSON.

Every case here is from a real run of the deck planner against a real syllabus,
taken from the log, and every one of them cost a 61-second repair call on the
provider's token budget — or, twice, killed the deck outright:

    Deck outline attempt 1 invalid: ['slides.2.objective: at most 120 characters']
    Deck outline attempt 2 invalid: ['slides.2.objective: at most 120 characters']
    -> "The deck outline did not match the required structure. Retry it."

Fifteen finished slides discarded over two characters. Retrying wrote headings of
natural length again, so the teacher had no way through.

The caps are real: a heading has to be readable from the back row. But enforcing
them by refusing the deck is the wrong end of the problem. They are enforced here
instead, by trimming at a word boundary and telling the teacher what was cut.
"""
import os

if os.getenv("AUDAXITY_DATABASE_INTEGRATION") != "1":
    os.environ.setdefault("DATABASE_URL",
                          "postgresql+psycopg://test:test@localhost/audaxity_test_unused")
os.environ["JWT_SECRET_KEY"] = "audaxity-test-only-not-a-real-secret"

from app.ai.materials import deck_sanitise as sanitise
from app.schemas.deck import OutlineSlide, PlanSlide


def _outline_slide(**extra):
    return {"id": 1, "stage": "define", "layout": "concept", "heading": "Greedy",
            "minutes": 5, "visual": "none", **extra}


def _plan_slide(**extra):
    return {"id": 1, "stage": "define", "layout": "concept", "heading": "Greedy",
            "minutes": 5, "definition": "A greedy algorithm takes the best step now.",
            "speaker_notes": "Explain the choice rule, then show it failing.", **extra}


# ---- the failure that killed the deck ------------------------------------------

def test_a_heading_two_characters_too_long_is_trimmed_not_refused():
    heading = "Understanding the Greedy Choice and the Divide and Conquer Strategy Today"
    assert len(heading) > 70
    raw = {"slides": [_outline_slide(heading=heading)]}

    trims = sanitise.fit_slides(raw, OutlineSlide)

    fitted = raw["slides"][0]["heading"]
    assert len(fitted) <= 70
    # Trimmed at a word boundary: a whole word goes, never half of one.
    assert fitted.startswith("Understanding the Greedy Choice and the Divide and Conquer")
    assert "Strateg" not in fitted or fitted.rstrip("…").endswith("Strategy")
    assert trims and "heading" in trims[0]
    OutlineSlide.model_validate(raw["slides"][0])


def test_the_trim_is_visible_so_a_teacher_knows_a_sentence_was_cut():
    raw = {"slides": [_outline_slide(objective="x " * 100)]}
    sanitise.fit_slides(raw, OutlineSlide)
    assert raw["slides"][0]["objective"].endswith("…")


def test_an_over_long_list_is_cut_rather_than_failing_the_slide():
    raw = {"slides": [_plan_slide(points=[f"point {n}" for n in range(9)])]}

    trims = sanitise.fit_slides(raw, PlanSlide)

    assert len(raw["slides"][0]["points"]) == 5
    assert any("cut from 9 to 5" in t for t in trims)


def test_nested_content_is_fitted_too():
    """The caps that bit hardest were inside comparison rows, not on the slide."""
    raw = {"slides": [_plan_slide(
        layout="comparison",
        comparison={"left_title": "Greedy", "right_title": "Divide and conquer",
                    "rows": [{"aspect": "How the problem is broken down at each step",
                              "left": "L" * 120, "right": "R"},
                             {"aspect": "Cost", "left": "n", "right": "n log n"}]})]}

    sanitise.fit_slides(raw, PlanSlide)

    row = raw["slides"][0]["comparison"]["rows"][0]
    assert len(row["aspect"]) <= 32
    assert len(row["left"]) <= 80
    PlanSlide.model_validate(raw["slides"][0])


def test_text_that_already_fits_is_left_exactly_as_written():
    heading = "Greedy versus divide and conquer"
    raw = {"slides": [_outline_slide(heading=heading)]}
    assert sanitise.fit_slides(raw, OutlineSlide) == []
    assert raw["slides"][0]["heading"] == heading


# ---- shapes that cost a repair call each ---------------------------------------

def test_an_agenda_sent_as_one_entry_is_wrapped():
    item = _plan_slide(layout="roadmap", agenda={"label": "Recap", "minutes": 5})
    sanitise.slide(item)
    assert item["agenda"] == [{"label": "Recap", "minutes": 5}]
    PlanSlide.model_validate(item)


def test_an_agenda_sent_as_a_mapping_becomes_entries():
    item = _plan_slide(layout="roadmap",
                       agenda={"Recap": 5, "Greedy": 20, "Divide and conquer": 20})
    sanitise.slide(item)
    assert item["agenda"] == [
        {"label": "Recap", "minutes": 5},
        {"label": "Greedy", "minutes": 20},
        {"label": "Divide and conquer", "minutes": 20},
    ]
    PlanSlide.model_validate(item)


def test_steps_written_as_sentences_keep_every_word():
    """`steps.1: Input should be a valid dictionary` — a real failure on slide 8."""
    item = _plan_slide(
        layout="worked_example", problem="Find the maximum subarray sum.", result="6",
        steps=["Divide the array at the midpoint: m = (lo + hi) // 2",
               "Solve each half recursively"])

    sanitise.slide(item)

    assert item["steps"][0] == {"title": "Divide the array at the midpoint",
                                "detail": "m = (lo + hi) // 2"}
    assert item["steps"][1] == {"title": "Solve each half recursively", "detail": None}
    PlanSlide.model_validate(item)


def test_questions_wrapped_in_objects_are_unwrapped():
    item = _plan_slide(layout="question",
                       questions=[{"question": "Why does the crossing case need a scan?"},
                                  {"text": "What is the recurrence here?"}])
    sanitise.slide(item)
    assert item["questions"] == ["Why does the crossing case need a scan?",
                                 "What is the recurrence here?"]
    PlanSlide.model_validate(item)


def test_speaker_notes_returned_as_paragraphs_are_joined():
    item = _plan_slide(speaker_notes=["Walk the room through the split.",
                                      "Then the combine step."])
    sanitise.slide(item)
    assert item["speaker_notes"] == ("Walk the room through the split. "
                                     "Then the combine step.")
    PlanSlide.model_validate(item)


def test_a_shape_it_cannot_read_is_left_for_the_validator():
    """Guessing at content is worse than a repair call. Only containers are fixed."""
    item = _plan_slide(layout="roadmap", agenda={"unknown": {"nested": "thing"}})
    sanitise.slide(item)
    assert item["agenda"] == {"unknown": {"nested": "thing"}}
