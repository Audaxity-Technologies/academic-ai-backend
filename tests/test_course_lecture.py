"""A lecture across several notes: the right classes, the asked-for length, real anchors.

The per-note guarantees are tested in test_lecture_script.py and are reused unchanged
here. What these tests cover is what is new: choosing the sources, sharing out the
minutes, and keeping every beat pointing at the note it came from after the merge.
"""
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.core.constants import NoteStatus
from app.schemas.lecture_script import GeneratedLectureScript
from app.services import course_lecture_service as combined


def beat(anchor, speech, pause=0.0):
    return {"anchor": anchor, "action": "focus", "intent": "explain",
            "speech": speech, "emphasis": [], "pause_after": pause}


def part(anchor="section:0", beats=None, opening="Right, let us begin.",
         closing=None):
    return GeneratedLectureScript.model_validate({
        "opening": opening,
        "closing": closing,
        "chapters": [{"title": "A chapter", "anchor": anchor,
                      "beats": beats or [beat(anchor, "Watch the second term here.")]}],
    })


def source(number, note_id=None, title=None, updated=None):
    note = SimpleNamespace(id=note_id or uuid4(), status=NoteStatus.APPROVED,
                           updated_at=updated or datetime(2026, 1, 1, tzinfo=UTC),
                           content={"sections": [{"heading": "h", "explanation": "e"}]},
                           title=title or f"Class {number}")
    return {"number": number, "note": note, "lecture": SimpleNamespace(id=uuid4()),
            "title": title or f"Class {number}"}


# ---- sharing out the minutes -------------------------------------------------


@pytest.mark.parametrize("count,total", [(1, 30), (2, 30), (3, 10), (4, 45),
                                         (7, 30), (11, 60), (5, 5)])
def test_the_minutes_always_add_up_to_what_was_asked_for(count, total):
    parts = combined.allocate_minutes(count, total)
    assert sum(parts) == total
    assert len(parts) == count


def test_the_spare_minutes_go_to_the_earliest_parts():
    # A student is paying most attention at the start, so that is where the
    # leftover minutes belong.
    assert combined.allocate_minutes(4, 30) == [8, 8, 7, 7]


def test_no_sources_means_no_minutes():
    assert combined.allocate_minutes(0, 30) == []


# ---- which note a beat belongs to --------------------------------------------


def test_an_anchor_survives_a_round_trip_through_its_prefix():
    assert combined.split_anchor(combined.prefix("section:2.formula:0", 3)) == (
        3, "section:2.formula:0")


def test_an_unprefixed_anchor_is_left_alone():
    assert combined.split_anchor("section:2") == (None, "section:2")


def test_a_malformed_prefix_is_not_mistaken_for_a_source():
    # 'nx:' looks prefixed but names no source. Returning None is what stops the
    # player scrolling to an arbitrary note.
    assert combined.split_anchor("nx:section:2") == (None, "nx:section:2")
    assert combined.split_anchor("notes:section:2") == (None, "notes:section:2")


def test_splitting_something_that_is_not_a_string_does_not_raise():
    assert combined.split_anchor(None) == (None, None)


# ---- merging -----------------------------------------------------------------


def test_every_anchor_carries_its_source_after_the_merge():
    merged = combined._merge([(0, part("section:0")), (1, part("section:1"))])
    anchors = [chapter["anchor"] for chapter in merged["chapters"]]
    assert anchors == ["n0:section:0", "n1:section:1"]
    for chapter in merged["chapters"]:
        index, _ = combined.split_anchor(chapter["anchor"])
        for item in chapter["beats"]:
            assert combined.split_anchor(item["anchor"])[0] == index
            assert item["source"] == index


def test_the_merge_opens_with_the_first_part_and_closes_with_the_last():
    merged = combined._merge([
        (0, part("section:0", opening="Today, dynamic programming.")),
        (1, part("section:1", closing="That is the module.")),
    ])
    assert merged["opening"] == "Today, dynamic programming."
    assert merged["closing"] == "That is the module."


def test_the_merge_composes_nothing_of_its_own():
    # Every spoken word must have come from a part that a validator already saw.
    first = part("section:0", opening="Opening line.", closing="Closing line.")
    merged = combined._merge([(0, first)])
    assert merged["opening"] == "Opening line."
    assert merged["closing"] == "Closing line."


def test_only_the_final_part_may_close_the_lecture():
    # Found in the running app: part 1 (greedy) signed off with "be ready for the
    # next lecture on dynamic programming", part 2 (dynamic programming) wrote no
    # closing, and the merge used part 1's — telling the student to go and learn
    # what they had just spent the lecture on.
    first = part("section:0", closing="Be ready for the next lecture on DP.")
    last = part("section:1", closing=None)
    merged = combined._merge([(0, first), (1, last)])
    assert merged["closing"] is None


def test_the_final_parts_closing_is_the_one_used():
    first = part("section:0", closing="More to come.")
    last = part("section:1", closing="That is the whole module.")
    merged = combined._merge([(0, first), (1, last)])
    assert merged["closing"] == "That is the whole module."


def test_length_is_measured_the_same_way_as_a_single_note():
    merged = combined._merge([(0, part("section:0", beats=[
        beat("section:0", " ".join(["word"] * 150), pause=5.0)]))])
    # 150 words at 150 words a minute is 60 seconds; the pause is capped at 4 by
    # the schema and added on top.
    assert combined._spoken_seconds(merged["chapters"]) == 64


# ---- choosing the sources ----------------------------------------------------


def _patch_course(monkeypatch, notes, module_ids=None):
    monkeypatch.setattr(combined, "_course_notes", lambda *a, **k: notes)
    monkeypatch.setattr(combined, "_module_note_ids", lambda *a, **k: module_ids)


def test_this_note_is_only_ever_itself(monkeypatch):
    notes = [source(n) for n in (1, 2, 3)]
    _patch_course(monkeypatch, notes)
    chosen = combined.resolve_sources(None, notes[1]["note"], uuid4(), None, "this")
    assert [item["number"] for item in chosen] == [2]


def test_everything_so_far_stops_at_the_note_the_student_is_reading(monkeypatch):
    notes = [source(n) for n in (1, 2, 3, 4, 5)]
    _patch_course(monkeypatch, notes)
    chosen = combined.resolve_sources(None, notes[2]["note"], uuid4(), None,
                                      "all_previous")
    # Up to and including class 3 — never class 4, which has not been taught yet
    # from this student's position in the course.
    assert [item["number"] for item in chosen] == [1, 2, 3]


def test_a_module_is_its_own_classes_in_teaching_order(monkeypatch):
    notes = [source(n) for n in (1, 2, 3, 4)]
    ids = {notes[1]["note"].id, notes[3]["note"].id}
    _patch_course(monkeypatch, notes, module_ids=ids)
    chosen = combined.resolve_sources(None, notes[1]["note"], uuid4(), None, "module")
    assert [item["number"] for item in chosen] == [2, 4]


def test_a_module_scope_with_no_syllabus_is_refused_not_narrowed(monkeypatch):
    # Giving a student one note and calling it "the module" would be a lie they
    # could not detect, so this raises instead.
    notes = [source(n) for n in (1, 2)]
    _patch_course(monkeypatch, notes, module_ids=None)
    with pytest.raises(HTTPException) as caught:
        combined.resolve_sources(None, notes[0]["note"], uuid4(), None, "module")
    assert caught.value.status_code == 409
    assert "modules" in caught.value.detail


def test_a_note_that_is_not_published_cannot_be_lectured_from(monkeypatch):
    _patch_course(monkeypatch, [source(1)])
    stranger = SimpleNamespace(id=uuid4(), title="A draft")
    with pytest.raises(HTTPException) as caught:
        combined.resolve_sources(None, stranger, uuid4(), None, "all_previous")
    assert caught.value.status_code == 409


def test_too_many_classes_are_capped_and_the_students_own_note_is_kept(monkeypatch):
    notes = [source(n) for n in range(1, 20)]
    _patch_course(monkeypatch, notes)
    here = notes[0]["note"]          # the oldest, which the cap would otherwise drop
    chosen = combined.resolve_sources(None, here, uuid4(), None, "all_previous")
    assert len(chosen) <= combined.MAX_SOURCES
    assert any(item["note"].id == here.id for item in chosen)


# ---- what the request may ask for --------------------------------------------


def test_a_length_nobody_would_listen_to_is_refused():
    for minutes in (0, 1, 4, 121, 10_000):
        with pytest.raises(HTTPException) as caught:
            combined.checked_request("module", minutes, "detailed", "en-IN")
        assert caught.value.status_code == 422


def test_an_unknown_scope_is_refused():
    with pytest.raises(HTTPException) as caught:
        combined.checked_request("everything", 30, "detailed", "en-IN")
    assert caught.value.status_code == 422


def test_an_unknown_style_or_language_falls_back_rather_than_failing():
    scope, minutes, style, language = combined.checked_request(
        "module", 30, "interpretive-dance", "klingon")
    assert (scope, minutes) == ("module", 30)
    assert style == combined.DEFAULT_STYLE
    assert language == combined.DEFAULT_LANGUAGE


# ---- staleness ---------------------------------------------------------------


class _Db:
    def __init__(self, notes):
        self._notes = {note.id: note for note in notes}

    def get(self, _model, note_id):
        return self._notes.get(note_id)


def _script(notes, written):
    return SimpleNamespace(sources=[
        {"note_id": str(note.id), "revision": written.isoformat(),
         "title": "t", "number": i + 1, "spoken": True}
        for i, note in enumerate(notes)
    ])


def test_a_lecture_is_fresh_while_none_of_its_sources_have_moved():
    written = datetime(2026, 2, 1, tzinfo=UTC)
    notes = [source(1, updated=written)["note"], source(2, updated=written)["note"]]
    assert combined.is_stale(_Db(notes), _script(notes, written)) is False


def test_editing_any_one_source_makes_the_whole_lecture_stale():
    written = datetime(2026, 2, 1, tzinfo=UTC)
    notes = [source(1, updated=written)["note"], source(2, updated=written)["note"]]
    notes[1].updated_at = written + timedelta(minutes=1)
    assert combined.is_stale(_Db(notes), _script(notes, written)) is True


def test_withdrawing_a_source_makes_the_lecture_stale():
    written = datetime(2026, 2, 1, tzinfo=UTC)
    notes = [source(1, updated=written)["note"]]
    notes[0].status = NoteStatus.DRAFT
    assert combined.is_stale(_Db(notes), _script(notes, written)) is True


def test_a_deleted_source_makes_the_lecture_stale():
    written = datetime(2026, 2, 1, tzinfo=UTC)
    notes = [source(1, updated=written)["note"]]
    assert combined.is_stale(_Db([]), _script(notes, written)) is True


# ---- continuation between the parts ------------------------------------------
# Telling a model "this is part 3 of 7" makes continuity a claim. These cover the
# part that makes it a fact: handing it what was actually said before.


def test_the_first_part_is_handed_no_recap():
    assert combined._recap([]) == ""


def test_a_later_part_is_told_what_ground_is_already_covered():
    recap = combined._recap([
        ("Greedy algorithms", part("section:0")),
        ("Divide and conquer", part("section:1")),
    ])
    assert "Greedy algorithms" in recap
    assert "Divide and conquer" in recap
    assert "already heard" in recap


def test_a_later_part_is_handed_the_actual_last_words_spoken():
    previous = part("section:0", beats=[
        beat("section:0", "First we set up the table."),
        beat("section:0", "And that is why the greedy choice fails here."),
    ])
    recap = combined._recap([("Greedy algorithms", previous)])
    assert "that is why the greedy choice fails here" in recap


def test_the_recap_keeps_the_spoken_lines_in_the_order_they_were_said():
    previous = part("section:0", beats=[
        beat("section:0", "Alpha."), beat("section:0", "Beta."),
        beat("section:0", "Gamma."),
    ])
    recap = combined._recap([("A class", previous)])
    assert recap.index("Alpha") < recap.index("Beta") < recap.index("Gamma")


def test_the_recap_does_not_grow_with_the_whole_lecture():
    # A twelve-part lecture must not carry eleven full scripts into the twelfth
    # prompt: the tokens would cost more than the lecture.
    many = [(f"Class {i}", part("section:0", beats=[
        beat("section:0", " ".join(["padding"] * 140))])) for i in range(11)]
    assert len(combined._recap(many)) < 3000


def test_the_prompt_carries_the_recap_and_tells_the_part_to_continue():
    note = {"title": "T", "summary": "s", "sections": [
        {"heading": "h", "explanation": "e"}]}
    recap = combined._recap([("Greedy algorithms", part("section:0", beats=[
        beat("section:0", "And that is the exchange argument.")]))])
    prompt = combined._part_prompt(note, "detailed", "en-IN", 10, 2, 3, "Module 2",
                                   recap)
    assert "Greedy algorithms" in prompt
    assert "exchange argument" in prompt
    assert "CARRY ON" in prompt
    # It must be the last thing the model reads: placed before the note's sections
    # it was ignored, and part 2 opened cold as if nothing had been said.
    assert prompt.rstrip().endswith("do not repeat ground already covered.")
    assert "part 2 of 3" in prompt
    # It must not sign off, or the student hears a closing speech mid-lecture.
    assert "Do not close the lecture" in prompt


def test_the_first_part_opens_the_lecture_and_does_not_close_it():
    note = {"title": "T", "summary": "s", "sections": [
        {"heading": "h", "explanation": "e"}]}
    prompt = combined._part_prompt(note, "detailed", "en-IN", 10, 1, 3, "Module 2")
    assert "part 1 of 3" in prompt
    assert "Do not close it" in prompt
    assert "already heard" not in prompt


def test_the_last_part_ties_the_parts_together():
    note = {"title": "T", "summary": "s", "sections": [
        {"heading": "h", "explanation": "e"}]}
    prompt = combined._part_prompt(note, "detailed", "en-IN", 10, 3, 3, "Module 2",
                                   combined._recap([("A class", part("section:0"))]))
    assert "Close the whole lecture" in prompt
    assert "tying" in prompt


def test_a_lecture_from_one_note_is_told_nothing_about_parts():
    note = {"title": "T", "summary": "s", "sections": [
        {"heading": "h", "explanation": "e"}]}
    prompt = combined._part_prompt(note, "detailed", "en-IN", 30, 1, 1, "T")
    assert "part 1 of 1" not in prompt
    assert "revision lecture" not in prompt


def test_the_length_rule_names_words_per_beat_not_just_a_total():
    # Told only a total, the model writes the right number of beats at ~23 words
    # each and lands a third short. The per-beat figure is what moves the length.
    rule = combined._budget_rule(30)
    assert "4500 words" in rule
    assert "35 to 45 words" in rule
    assert "118 beats" in rule


def test_a_very_short_part_still_asks_for_enough_beats_to_be_a_lecture():
    assert "6 beats" in combined._budget_rule(1)


# ---- the audio positions must match what the player counts -------------------


def test_the_spoken_lines_are_opening_then_beats_then_closing():
    # The voice endpoint looks audio up by position in this list, and the
    # player's `flatten` counts the same way. If the two ever disagreed the
    # student would hear one line while reading another.
    from app.api.v1.lecture_voice import script_lines

    script = SimpleNamespace(
        opening="Here is the opening.",
        closing="Here is the closing.",
        chapters=[
            {"beats": [{"speech": "One."}, {"speech": "Two."}]},
            {"beats": [{"speech": "Three."}]},
        ],
    )
    assert script_lines(script) == [
        "Here is the opening.", "One.", "Two.", "Three.", "Here is the closing."]


def test_a_lecture_with_no_closing_has_no_trailing_line():
    from app.api.v1.lecture_voice import script_lines

    script = SimpleNamespace(opening="Open.", closing=None,
                             chapters=[{"beats": [{"speech": "One."}]}])
    assert script_lines(script) == ["Open.", "One."]


def test_a_malformed_chapter_does_not_break_the_line_list():
    from app.api.v1.lecture_voice import script_lines

    script = SimpleNamespace(opening="Open.", closing=None,
                             chapters=[None, {"beats": None},
                                       {"beats": [None, {"speech": "Real."}]}])
    assert script_lines(script) == ["Open.", "", "Real."]
