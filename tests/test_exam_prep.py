"""Exam prep: the student's sentence, read by rules, and the notes cut to fit it."""
from uuid import uuid4

import pytest

from app.services.course_evidence import course_map, module_asked_about, structured_evidence
from app.services.exam_prep_service import (
    build_pack, key_idea, lecture_material, parse_request,
)


def _lecture(title, headings, stressed=(), words=180):
    return lecture_material({
        "lecture_id": uuid4(), "note_id": uuid4(), "title": title, "content": {
            "summary": f"About {title}.", "revision_summary": f"Recap of {title}.",
            "sections": [{
                "heading": heading,
                "explanation": f"We start with housekeeping today. {heading} means this exact thing. "
                               + "Filler words follow here. " * (words // 4),
                "definitions": [{"term": heading, "definition": "its meaning"}],
                "formulas": [f"{heading} = 1"],
                "examples": [{"description": "long", "illustration": "word " * 60},
                             {"description": "short", "illustration": "word " * 10}],
                "instructor_emphasis": [f"{heading} is asked every year"] if heading in stressed else [],
                "common_misconceptions": [f"{heading} is not that"],
            } for heading in headings],
            "questions_and_answers": [{"question": f"What is {title}?", "answer": "It."}] * 4,
        }})


@pytest.fixture
def course():
    return [
        {"id": "m1", "number": 1, "title": "Sorting Methods",
         "lectures": [_lecture("Sorting", ["Merge sort", "Heap sort"], stressed=("Heap sort",))]},
        {"id": "m2", "number": 2, "title": "Graph Algorithms",
         "lectures": [_lecture("Graphs", ["Shortest paths", "Spanning trees"])]},
    ], [{"number": 3, "title": "String Matching"}]


@pytest.mark.parametrize("text, minutes", [
    ("i have exam i want to prepare for it in 5 hours", 300),
    ("two hours", 120), ("1.5 hrs", 90), ("an hour and a half", 90), ("half an hour", 30),
    ("1 hour 30 minutes", 90), ("45 min", 45), ("2 hours a day for 3 days", 360),
    ("exam in 2 days", 360), ("exam in 3 days, I have 4 hours", 240),
    ("cover module 5", None), ("everything please", None),
])
def test_time_is_read_from_ordinary_words(text, minutes):
    assert parse_request(text).minutes == minutes


@pytest.mark.parametrize("text, chosen, skipped", [
    ("modules 1, 2 and 4", {1, 2, 4}, set()), ("module 2-4", {2, 3, 4}, set()),
    ("unit two", {2}, set()), ("skip module 2", set(), {2}),
    ("i already know chapter 1, do module 3", {3}, {1}),
    ("module 3 and 2 hours", {3}, set()),
])
def test_modules_are_chosen_or_left_out(text, chosen, skipped):
    request = parse_request(text)
    assert (request.modules, request.skip_modules) == (chosen, skipped)


def test_the_request_the_feature_was_asked_for_with(course):
    request = parse_request("i have exam i want to prepare for it in 5 hours, "
                            "with easy examples all important things example")
    assert request.minutes == 300 and request.easy and request.stressed
    assert "examples" in request.want
    pack = build_pack(*course, request)
    assert [m["title"] for m in pack["modules"]] == ["Sorting Methods", "Graph Algorithms"]
    assert all(s["examples"][0]["title"] == "short" for m in pack["modules"] for s in m["sections"])
    assert pack["left_out"] == 0 and pack["practice_minutes"] > 0


@pytest.mark.parametrize("minutes", [10, 20, 30, 60, 120, 600])
def test_the_plan_fits_the_time(course, minutes):
    pack = build_pack(*course, parse_request(f"{minutes} minutes"))
    # Whole-minute steps can round up by a minute or two, never by a module.
    assert pack["minutes_planned"] <= minutes + 2
    assert sum(len(m["sections"]) for m in pack["modules"]) + pack["left_out"] == 4


def test_what_the_teacher_stressed_gets_the_detail_first(course):
    pack = build_pack(*course, parse_request("14 minutes"))
    order = ["one line", "core", "essentials", "with examples", "full notes"]
    levels = {s["heading"]: order.index(s["level"]) for m in pack["modules"] for s in m["sections"]}
    assert levels["Heap sort"] == max(levels.values()) > min(levels.values())


def test_nothing_is_written_only_chosen(course):
    modules, empty = course
    stored = str(modules)
    for text in ("", "10 minutes", "in detail", "only formulas"):
        for module in build_pack(modules, empty, parse_request(text))["modules"]:
            for section in module["sections"]:
                for piece in [section["explanation"], *section["stressed"], *section["formulas"],
                              *section["mistakes"], *(e["text"] for e in section["examples"]),
                              *section["idea"].split(". ")]:
                    assert piece.strip(". ") in stored


def test_only_and_no_are_obeyed(course):
    pack = build_pack(*course, parse_request("only formulas and definitions"))
    for section in (s for m in pack["modules"] for s in m["sections"]):
        assert section["formulas"] and section["definitions"]
        assert not (section["examples"] or section["mistakes"] or section["idea"])
    pack = build_pack(*course, parse_request("in detail, no examples"))
    assert not any(s["examples"] for m in pack["modules"] for s in m["sections"])


def test_a_module_without_notes_and_an_unknown_topic_are_said_out_loud(course):
    pack = build_pack(*course, parse_request("module 2 and 3"))
    assert [m["number"] for m in pack["modules"]] == [2]
    assert "String Matching" in pack["problems"][0]
    pack = build_pack(*course, parse_request("only quantum physics"))
    assert "quantum physics" in pack["problems"][0] and len(pack["modules"]) == 2
    pack = build_pack(*course, parse_request("only heap sort"))
    assert [s["heading"] for m in pack["modules"] for s in m["sections"]] == ["Heap sort"]


def test_an_empty_course_gives_an_empty_pack():
    pack = build_pack([], [{"number": 1, "title": "Intro"}], parse_request("5 hours"))
    assert pack["modules"] == [] and pack["schedule"] == [] and pack["minutes_planned"] == 0


def test_the_key_idea_skips_housekeeping():
    assert key_idea({"heading": "Heap sort", "explanation":
                     "Assignments are due Friday. Heap sort builds a heap. It then removes the root. "
                     "Any heap sort runs in n log n."}) == (
        "Heap sort builds a heap. Any heap sort runs in n log n.")


# --- the whole-course tutor ---------------------------------------------------------------

def test_a_module_is_recognised_by_number_or_name(course):
    modules, _ = course
    assert module_asked_about("teach me module 2", modules)["id"] == "m2"
    assert module_asked_about("explain graph algorithms", modules)["id"] == "m2"
    assert module_asked_about("what is a heap?", modules) is None


def test_next_continues_the_module_and_a_new_question_does_not(course):
    modules, _ = course
    earlier = ["teach me module 1"]
    for text in ("next", "Next part", "quiz me on this", "ok, continue"):
        evidence = structured_evidence(text, earlier, modules)
        assert [e["source"]["title"] for e in evidence] == ["Merge sort", "Heap sort"], text
    assert structured_evidence("ok so why is it slow?", earlier, modules) is None


def test_what_the_teacher_stressed_comes_from_the_notes_not_a_search(course):
    modules, _ = course
    evidence = structured_evidence("what did my teacher stress?", [], modules)
    assert [e["source"]["title"] for e in evidence] == ["Heap sort"]
    assert "asked every year" in evidence[0]["text"]
    # Naming a topic makes it an ordinary question again.
    assert structured_evidence("important points about merge sort", [], modules) is None
    assert len(structured_evidence("give me the whole syllabus in short", [], modules)) == 2


def test_the_map_says_what_is_not_taught_yet(course):
    text = course_map(*course)
    assert "Module 1: Sorting Methods (Sorting)" in text
    assert "Not taught yet: Module 3: String Matching" in text


def test_every_kind_of_evidence_can_be_cited(course):
    # The answer is returned through this schema: an id it refuses is a 500 after the
    # model has already been paid for.
    from app.schemas.search import RAGSource

    modules, _ = course
    for question in ("teach me module 1", "what did my teacher stress?",
                     "which examples did the teacher use?", "the whole syllabus in short"):
        sources = [RAGSource(id=n, **e["source"]) for n, e in
                   enumerate(structured_evidence(question, [], modules), start=1)]
        assert len({s.chunk_id for s in sources}) == len(sources) > 0
