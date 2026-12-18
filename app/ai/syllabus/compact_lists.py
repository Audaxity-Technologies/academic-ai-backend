"""Turn a module body written as one run of text into the topics it lists.

Most Indian university syllabi — VIT's among them — print a module's content as a
single paragraph:

    Introduction to OS: Functionality of OS - OS design issues - Structuring methods
    (monolithic, layered, modular, micro-kernel models) - Abstractions, processes,
    resources - Influence of security, networking, and multimedia.

The structuring prompt asks the model to split runs like this into topics, and
sometimes it does not. It returns one topic titled "Content" holding the whole
paragraph as its description, and the syllabus arrives with one topic per module and
no subtopics. An uploaded Operating Systems syllabus came back exactly that way, all
eight modules.

Asking the model more firmly would make this rarer, not impossible. So the split is
also done here, deterministically, after the model returns. Nothing is invented:
every title produced is a span of the description the model copied from the source,
and the grounding step that follows checks those titles against the source pages
like any other.

The rules are deliberately conservative, because a wrong split is worse than none:

- Split only on a dash with spaces round it (" - ", " – ", " — ") or a semicolon.
  "micro-kernel" and "Non-preemptive" survive.
- Never split inside brackets: "(monolithic, layered, modular)" stays whole.
- A colon makes a group, but only within its own segment: "Deadlock handling
  mechanisms: prevention, avoidance, detection, recovery" is a topic with that one
  subtopic. A group never carries over the next dash, because syllabi use the same
  dash inside a group and between topics, and carrying it filed "Deadlocks" under
  "CPU Scheduling". A comma list before the colon, as in "Main memory management,
  Memory allocation strategies, Virtual memory: …", gives a topic per name.
- Commas elsewhere are left alone. "Influence of security, networking, and
  multimedia" is one topic, and splitting it would produce "and multimedia".
- Fewer than three items is not a list worth restructuring.
"""
from __future__ import annotations

import re

from app.schemas.syllabus_document import SyllabusHierarchy, TopicNode

# Titles a model uses when it has a body of text and no heading for it. Replacing one
# loses nothing, because it was never in the source.
PLACEHOLDER_TITLES = frozenset({
    "content", "contents", "topics", "topic", "syllabus", "description",
    "details", "module content", "module contents", "course content",
    "unit content", "unit contents", "topics covered",
})

_ITEM_SEPARATOR = r"\s+[-–—]\s+|\s*;\s*"
_COMMA = r",\s*"
_MIN_ITEMS = 3
_MAX_ITEMS = 120
_MAX_TITLE = 255
_TRIM = " \t\n.,;:"


_PAIRS = {")": "(", "]": "[", "}": "{"}


def _mask_brackets(text: str) -> str:
    """The same text with every character inside a matched bracket pair blanked out.

    Same length as the input, so a separator found in the mask is at the same
    position in the original, and separators inside brackets are never found.

    Matched pairs only. Syllabi have typos: VIT's own Operating Systems syllabus
    opens "Virtualization (Hardware/Software, Server, Service, Network" and never
    closes it, and treating everything after that "(" as bracketed hid every
    separator in the rest of the module. An unclosed bracket now masks nothing.
    """
    chars = list(text)
    stack: list[tuple[str, int]] = []
    for index, char in enumerate(text):
        if char in "([{":
            stack.append((char, index))
        elif char in _PAIRS:
            # Close the nearest matching opener; openers left above it were never
            # closed, so they are dropped rather than allowed to mask.
            for depth in range(len(stack) - 1, -1, -1):
                if stack[depth][0] == _PAIRS[char]:
                    start = stack[depth][1]
                    del stack[depth:]
                    for masked in range(start, index + 1):
                        chars[masked] = "_"
                    break
    return "".join(chars)


def _split(text: str, pattern: str) -> list[str]:
    masked = _mask_brackets(text)
    parts, start = [], 0
    for match in re.finditer(pattern, masked):
        parts.append(text[start:match.start()])
        start = match.end()
    parts.append(text[start:])
    return [part.strip(_TRIM) for part in parts if part.strip(_TRIM)]


def _top_level_colon(text: str) -> int | None:
    index = _mask_brackets(text).find(":")
    return index if index >= 0 else None


def parse_compact_list(text: str | None, pages: list[int] | None = None) -> list[TopicNode] | None:
    """The topics a run-on module body lists, or None when it is not such a list.

    None rather than an empty list, so a caller can tell "leave this alone" from
    "this listed nothing". Any doubt returns None: the model's own output stands.
    """
    if not text or not text.strip():
        return None
    segments = _split(text.strip(), _ITEM_SEPARATOR)
    if len(segments) < _MIN_ITEMS:
        return None

    def node(title: str) -> TopicNode:
        return TopicNode(title=title, pages=list(pages or []))

    items: list[TopicNode] = []
    for segment in segments:
        colon = _top_level_colon(segment)
        if colon is None:
            items.append(node(segment))
            continue
        label, rest = segment[:colon].strip(_TRIM), segment[colon + 1:].strip(_TRIM)
        heads = _split(label, _COMMA) if label else []
        for head in heads[:-1]:
            items.append(node(head))
        if not heads:
            if rest:
                items.append(node(rest))
            continue
        group = node(heads[-1])
        # The group holds what follows its colon in this segment and nothing more.
        # A flat list of right topics is worth more than a confident wrong tree:
        # these feed lecture coverage, and a topic filed under the wrong parent
        # rolls its coverage up into the wrong place.
        if rest:
            group.subtopics.append(node(rest))
        items.append(group)

    titles = [item.title for item in items] + [
        sub.title for item in items for sub in item.subtopics]
    if len(titles) < _MIN_ITEMS or len(titles) > _MAX_ITEMS:
        return None
    if any(len(title) > _MAX_TITLE or len(title) < 2 for title in titles):
        return None
    return items


def is_placeholder(title: str) -> bool:
    return title.strip().strip(_TRIM).casefold() in PLACEHOLDER_TITLES


def expand_compact_lists(hierarchy: SyllabusHierarchy) -> tuple[int, int]:
    """Split run-on module bodies the model left whole. Changes `hierarchy` in place.

    Returns how many bodies were split and how many topics they became, so the
    report can say so. Three cases, all from the same failure:

    - A topic with a placeholder title ("Content") whose description is a list:
      replaced by the topics it lists.
    - A real topic with no subtopics whose description is a list: keeps its title
      and gains the list as subtopics.
    - A unit with no topics at all whose description is a list: gains them.
    """
    expanded = created = 0

    def visit(topics: list[TopicNode]) -> list[TopicNode]:
        nonlocal expanded, created
        result: list[TopicNode] = []
        for topic in topics:
            if topic.subtopics:
                topic.subtopics = visit(topic.subtopics)
                result.append(topic)
                continue
            parsed = parse_compact_list(topic.description, topic.pages)
            if parsed is None:
                # Not a list, but a topic called "Content" still matches nothing a
                # teacher says in a lecture. Its description is the source's own
                # words for what the module teaches, so that is its title.
                description = (topic.description or "").strip().strip(_TRIM)
                if is_placeholder(topic.title) and 2 <= len(description) <= _MAX_TITLE:
                    topic.title = description
                    topic.description = None
                    expanded += 1
                    created += 1
                result.append(topic)
                continue
            expanded += 1
            created += sum(1 + len(item.subtopics) for item in parsed)
            if is_placeholder(topic.title):
                result.extend(parsed)
            else:
                topic.subtopics = parsed
                topic.description = None
                result.append(topic)
        return result

    for unit in hierarchy.units:
        if not unit.topics:
            parsed = parse_compact_list(unit.description, unit.pages)
            if parsed is not None:
                expanded += 1
                created += sum(1 + len(item.subtopics) for item in parsed)
                unit.topics = parsed
                unit.description = None
            continue
        unit.topics = visit(unit.topics)
    return expanded, created
