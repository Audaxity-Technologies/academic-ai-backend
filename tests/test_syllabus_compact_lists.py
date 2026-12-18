"""Splitting run-on module bodies that the structuring model left whole.

Every case here is taken from, or shaped like, the VIT Operating Systems syllabus
(BCSE303L) whose upload came back with one topic titled "Content" per module.
"""
from app.ai.syllabus.compact_lists import (
    expand_compact_lists, is_placeholder, parse_compact_list,
)
from app.schemas.syllabus_document import SyllabusHierarchy


def titles(nodes):
    return [node.title for node in nodes]


def tree(nodes):
    return [(node.title, tree(node.subtopics)) if node.subtopics else node.title
            for node in nodes]


def hierarchy(*units):
    return SyllabusHierarchy.model_validate({"units": list(units)})


# ------------------------------------------------------------ the parsing rules

def test_splits_on_spaced_dashes_and_keeps_hyphenated_words():
    parsed = parse_compact_list(
        "Paging - Segmentation – Demand Paging — Micro-kernel design")
    assert titles(parsed) == ["Paging", "Segmentation", "Demand Paging",
                              "Micro-kernel design"]


def test_never_splits_inside_brackets():
    parsed = parse_compact_list(
        "Structuring methods (monolithic - layered, modular) - OS design issues"
        " - Abstractions")
    assert titles(parsed) == [
        "Structuring methods (monolithic - layered, modular)",
        "OS design issues", "Abstractions"]


def test_an_unclosed_bracket_does_not_swallow_the_rest():
    # Verbatim from the syllabus: the "(" after Virtualization is never closed.
    # Treating it as open hid every separator after it, and the whole module was
    # left as one topic.
    parsed = parse_compact_list(
        "Virtual Machines - Virtualization (Hardware/Software, Server, Service, "
        "Network - Hypervisors - Container virtualization - Journaling")
    assert titles(parsed) == [
        "Virtual Machines",
        "Virtualization (Hardware/Software, Server, Service, Network",
        "Hypervisors", "Container virtualization", "Journaling"]


def test_a_colon_group_holds_only_its_own_segment():
    # The rule the first version got wrong. Carrying "CPU Scheduling:" forward
    # filed Deadlocks under it, and coverage of deadlocks rolled up into the
    # wrong topic.
    parsed = parse_compact_list(
        "Processes Scheduling - CPU Scheduling: Pre-emptive, non-pre-emptive - "
        "Multiprocessor scheduling - Deadlocks - Deadlock handling mechanisms: "
        "prevention, avoidance, detection, recovery.")
    assert tree(parsed) == [
        "Processes Scheduling",
        ("CPU Scheduling", ["Pre-emptive, non-pre-emptive"]),
        "Multiprocessor scheduling",
        "Deadlocks",
        ("Deadlock handling mechanisms", ["prevention, avoidance, detection, recovery"]),
    ]


def test_a_comma_list_before_a_colon_names_several_topics():
    parsed = parse_compact_list(
        "Main memory management, Memory allocation strategies, Virtual memory: "
        "Hardware support for virtual memory (caching, TLB) – Paging - Thrashing")
    assert tree(parsed) == [
        "Main memory management",
        "Memory allocation strategies",
        ("Virtual memory", ["Hardware support for virtual memory (caching, TLB)"]),
        "Paging",
        "Thrashing",
    ]


def test_commas_elsewhere_are_left_alone():
    # Splitting would produce "and multimedia", which nobody teaches.
    parsed = parse_compact_list(
        "OS design issues - Abstractions - Influence of security, networking, "
        "and multimedia")
    assert "Influence of security, networking, and multimedia" in titles(parsed)


def test_too_short_to_be_a_list_is_left_alone():
    assert parse_compact_list("Paging - Segmentation") is None
    assert parse_compact_list("Current trends in operating systems.") is None
    assert parse_compact_list(None) is None
    assert parse_compact_list("   ") is None


def test_pages_are_inherited():
    parsed = parse_compact_list("A topic - Another topic - A third", pages=[2, 3])
    assert all(node.pages == [2, 3] for node in parsed)


def test_placeholder_titles():
    assert is_placeholder("Content")
    assert is_placeholder(" contents: ")
    assert is_placeholder("Topics covered")
    assert not is_placeholder("Virtual memory")


# ---------------------------------------------- what happens to the hierarchy

def test_a_placeholder_topic_is_replaced_by_what_it_lists():
    h = hierarchy({"title": "Memory Management", "topics": [{
        "title": "Content",
        "description": "Paging - Segmentation - Thrashing - Working Set.",
    }]})
    expanded, created = expand_compact_lists(h)
    assert titles(h.units[0].topics) == ["Paging", "Segmentation", "Thrashing",
                                         "Working Set"]
    assert (expanded, created) == (1, 4)


def test_a_real_topic_keeps_its_title_and_gains_subtopics():
    h = hierarchy({"title": "Memory", "topics": [{
        "title": "Virtual memory",
        "description": "Paging - Segmentation - Thrashing",
    }]})
    expand_compact_lists(h)
    topic = h.units[0].topics[0]
    assert topic.title == "Virtual memory"
    assert titles(topic.subtopics) == ["Paging", "Segmentation", "Thrashing"]
    # The list now lives in the subtopics; showing it twice helps nobody.
    assert topic.description is None


def test_a_lone_placeholder_takes_its_description_as_title():
    h = hierarchy({"title": "Contemporary Issues", "topics": [{
        "title": "Content",
        "description": "Current trends and emerging topics in operating systems.",
    }]})
    expand_compact_lists(h)
    assert titles(h.units[0].topics) == [
        "Current trends and emerging topics in operating systems"]


def test_a_unit_with_no_topics_gains_them_from_its_description():
    h = hierarchy({"title": "Concurrency", "topics": [],
                   "description": "Semaphores - Monitors - Scalable Locks"})
    expand_compact_lists(h)
    assert titles(h.units[0].topics) == ["Semaphores", "Monitors", "Scalable Locks"]


def test_a_well_structured_hierarchy_is_left_exactly_as_it_was():
    # The model did its job: nothing here should move.
    data = {"title": "Scheduling", "topics": [
        {"title": "CPU Scheduling", "subtopics": [
            {"title": "FCFS"}, {"title": "Round robin"}]},
        {"title": "Deadlocks", "description": "Conditions for deadlock."},
    ]}
    h = hierarchy(data)
    before = h.model_dump()
    assert expand_compact_lists(h) == (0, 0)
    assert h.model_dump() == before


def test_nested_placeholders_are_found_too():
    h = hierarchy({"title": "Unit", "topics": [{
        "title": "Synchronization", "subtopics": [{
            "title": "Content",
            "description": "Semaphores - Monitors - Peterson's solution",
        }]}]})
    expand_compact_lists(h)
    assert titles(h.units[0].topics[0].subtopics) == [
        "Semaphores", "Monitors", "Peterson's solution"]
