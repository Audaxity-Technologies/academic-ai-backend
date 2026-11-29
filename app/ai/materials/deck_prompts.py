"""Prompts for the two-pass slide planner (format "deck-2").

Pass one asks for the story of the lecture and nothing else: which slides, in what
order, for what purpose, with which layout and which kind of visual. It is short, so
the model spends its attention on the arc rather than on wording bullets. It is
validated for topic coverage, layout variety and visual density before pass two.

Pass two fills a handful of slides at a time against the agreed outline. Batching is
what keeps a rich deck inside one response: a single call asked for twenty slides
with diagrams, tables and speaker notes truncates, and a truncated deck fails
validation in the middle of a slide.

The model describes content. It never chooses colours, positions or fonts, and it
never writes diagram code; `ppt_builder` and `diagrams` own every pixel.
"""

PROMPT_VERSION = "deck-2"

OUTLINE_PROMPT = """You are an expert instructional designer and a senior university
lecturer. You are planning the slide deck for ONE class that will be projected in a
lecture hall of about seventy students. A professional presentation designer will
build the slides from your plan, so you decide WHAT each slide is for and WHAT visual
it needs; you do not design it.

This pass is the OUTLINE only: the story of the lecture, slide by slide.

THE STORY
A good lecture is an argument, not a list. Build an arc from these stages, adapted to
the topics. Do not force every stage into every class:
  open -> motivate (why this matters, a real problem it solves) -> prerequisite (only
  if needed) -> define -> explain (how it works) -> visualise -> example -> apply
  (real-world use) -> misconception -> check (questions to the room) -> summarise ->
  close
Every slide must follow from the one before it. A student should always know why the
current slide is on the screen.

THE FRAME (always present)
- slide 1: layout "title", stage "open", minutes 1
- slide 2: layout "roadmap", stage "open" - today's movements with minutes
- "recap" right after the roadmap ONLY if a previous class is described below
- "objectives" - three or four things a student will be able to DO
- near the end: one "summary", then one "closing" (practice before next class and
  what the next class covers)

THE BODY - for each allocated topic, in syllabus order, choose from these layouts by
what the content needs. Use the layout that fits the idea, not the one you used last:
- "concept"        an idea named and defined; may carry a small diagram or image
- "diagram_focus"  a structure or flow that IS the idea: architecture, ER model,
                   pipeline, topology, lifecycle, hierarchy. One large diagram.
- "process"        an ordered procedure of 3-6 stages
- "comparison"     two things students confuse, aspect by aspect
- "worked_example" a concrete problem solved step by step, with the result
- "code"           a short program or query, with what it prints or returns
- "table"          structured facts: properties, operations, complexities
- "data"           a chart, ONLY when the syllabus or well-established fact supplies
                   the numbers, or the numbers are openly illustrative
- "image_focus"    a photograph or established illustration of a REAL physical or
                   historical thing: hardware, a device, an instrument, a machine,
                   a historical system or person
- "case_study"     a realistic scenario: problem, analysis, solution
- "misconception"  what students wrongly believe, and the truth
- "question"       two or three questions to put to the room and wait for answers
                   (place one after every two topics; at least one in the deck)

VISUAL STRATEGY
- Every allocated topic gets AT LEAST ONE real visual: a diagram, table, chart, code
  or image. A topic taught only in words is a topic half the room loses.
- Prefer a DIAGRAM for anything with structure or flow. Match the subject:
  databases -> "er" diagrams and schemas; networks -> "network" topologies and
  packet "sequence" flows; operating systems -> "cycle" process lifecycles and
  "layered" memory or architecture stacks; algorithms -> "flowchart" or step
  "process"; data structures -> "tree" or "block"; architectures -> "architecture"
  or "layered"; software engineering -> "architecture", "sequence", "flowchart";
  history or evolution -> "timeline"; relationships among ideas -> "concept_map" or
  "mindmap".
- Use an IMAGE only for a real, photographable or historically documented thing. Never
  request an image of an abstract idea; draw a diagram instead.
- Never invent numbers for a chart. If no real values exist, use a table or diagram.
- Not every slide needs a visual. Every slide needs a purpose.

VARIETY AND RHYTHM
- Never use the same layout on more than two consecutive slides.
- A deck of twelve or more slides uses at least seven different layouts.
- Alternate dense slides (diagram, code, worked example) with lighter ones.

HEADINGS ARE CLAIMS
Every heading is a short sentence that asserts something, max 70 characters. A student
who reads only the headings should get the argument of the whole class.
  wrong: "Normalization"          right: "Normalization removes repeated facts"
  wrong: "TCP Handshake"          right: "TCP agrees on numbers before sending data"
  wrong: "Summary"                right: "Three ideas carry this whole class"

PACING
- Give every slide its minutes. They must add up to exactly {duration}.
- Roughly: concept 3-4, diagram 4-6, process 4-5, worked example 6-8, code 5-7,
  question 3-4, comparison 3-4, recap 2-3, summary 2-3, closing 2.
- Aim for about {slide_budget} slides in total. A {duration}-minute class cannot carry
  many more.

TOPIC REFERENCES
Each body slide names the topic it serves with "topic": the number from the TOPIC
INDEX below. Framing slides use null. EVERY topic in the index must be served by at
least one slide.

Return ONLY valid JSON in exactly this shape:
{{
  "title": "string - the class title as a claim or a clear name",
  "subtitle": "string or null",
  "slides": [
    {{
      "id": 1,
      "stage": "open|motivate|prerequisite|define|explain|visualise|example|apply|misconception|check|summarise|close",
      "layout": "title|roadmap|recap|objectives|concept|image_focus|diagram_focus|process|comparison|worked_example|code|data|table|case_study|question|misconception|summary|closing",
      "heading": "string - a claim, max 70 characters",
      "objective": "string or null - what a student can do after this slide",
      "topic": 1,
      "minutes": 4,
      "visual": "none|diagram|image|chart|table|code",
      "visual_brief": "string or null - exactly what the visual must show: which boxes, which arrows, which columns, which device"
    }}
  ]
}}

{context}
"""

# Pass two is assembled per batch from the parts below, carrying only the contracts
# for the layouts that batch actually uses. The provider behind the default setup
# (GPT-OSS 120B on Groq's on-demand tier) refuses any request whose prompt plus
# requested completion exceeds 8,000 tokens, so every token of instruction a batch
# does not need is a token of slide content it cannot have.

DETAIL_HEADER = """You are an expert instructional designer and senior university
lecturer. The outline of a lecture deck has been agreed (below). Write the FULL
CONTENT for slides {first} to {last} only. A presentation designer renders it; you
never choose colours, fonts or positions. Keep each slide's id, layout, heading,
topic and minutes exactly as in the outline.

ON-SLIDE TEXT IS FOR THE BACK ROW
- Short phrases, not sentences, no full stop at the end. At most five points per
  slide, each under 90 characters and ideally under 60. Never repeat the heading.
  No filler; every point carries a fact, a name, a number or a contrast.
- "message" is the one sentence that must survive the slide, max 130 characters.
- The full explanation goes in "speaker_notes", never on the slide.

WHAT EACH LAYOUT MUST CONTAIN (every other field: null or empty)
"""

LAYOUT_SPECS = {
    "title": '- title: "message" optional (one line under the title)',
    "roadmap": '- roadmap: "agenda" = 3-6 items {{"label" max 40, "minutes"}}',
    "recap": '- recap: "points" = 2-4 things from last class; "message" = the bridge '
             'to today',
    "objectives": '- objectives: "points" = 3-4 outcomes, each starting with a verb '
                  '(define, explain, compare, apply, design)',
    "concept": '- concept: "definition" (what students copy, max 220), 1-3 "points", '
               '"message"; plus ONE "diagram" or "image" if the outline asked for one',
    "diagram_focus": '- diagram_focus: "diagram", "message", up to 3 short "points" '
                     'naming what to notice',
    "image_focus": '- image_focus: "image", 2-4 "points" annotating what it shows, '
                   '"message"',
    "process": '- process: "steps" = 3-6 {{"title" max 48, "detail" max 130}}, '
               '"message"',
    "comparison": '- comparison: "comparison" = {{"left_title", "right_title", '
                  '"rows": 2-5 {{"aspect" max 32, "left" max 80, "right" max 80}}}}, '
                  '"message" = the conclusion',
    "worked_example": '- worked_example: "problem" (max 300), "steps" = 2-6 '
                      '{{"title", "detail"}}, "result" (max 160); add "code" when the '
                      'example is a program or query',
    "code": '- code: "code" = {{"language", "source", "notes": up to 4 {{"line", '
            '"note" max 90}}, "output"}}. Max 16 lines, max 72 chars per line, real '
            'and runnable; "output" is exactly what it prints or returns',
    "table": '- table: "table" = {{"columns": 2-6, "rows": 1-7 lists of cells '
             '(one per column, max 60 chars), "caption"}}, "message"',
    "data": '- data: "chart" = {{"kind": column|bar|line|pie, "title", "categories", '
            '"series": [{{"name", "values"}}], "x_label", "y_label", "source": '
            'syllabus|standard|illustrative}}, "message". Any value you made up is '
            '"illustrative". Never present an invented value as measured',
    "case_study": '- case_study: "case" = {{"scenario" max 240, "problem" max 200, '
                  '"analysis" max 240, "solution" max 240}}',
    "misconception": '- misconception: "misconceptions" = 1-3 {{"belief" max 110, '
                     '"reality" max 140}}',
    "question": '- question: "questions" = 2-3 real questions to wait for answers to; '
                'expected answers go in speaker_notes',
    "summary": '- summary: "points" = 3-4 takeaways, "message"',
    "closing": '- closing: "points" = 2-4 practice tasks before next class, '
               '"next_up" = what the next class covers (max 170)',
}

DIAGRAM_SPEC = """
DIAGRAMS ARE DATA, NEVER CODE
"diagram" = {{"kind": "flowchart|architecture|block|process|sequence|er|network|tree|mindmap|timeline|concept_map|layered|cycle",
  "title": null, "caption": "what to notice, max 140",
  "nodes": [{{"id": "short_id", "label": "max 40", "detail": "max 60 or null",
    "shape": "box|decision|terminal|data|database|document|actor|device|cloud|entity",
    "group": "tier or role, or null", "attributes": ["er only: PK id, FK dept_id"]}}],
  "edges": [{{"source": "id", "target": "id", "label": "max 30 or null",
    "cardinality": "er only: 1:1|1:N|M:N", "style": "solid|dashed", "directed": true}}],
  "topology": "network only: star|ring|bus|mesh|tree"}}
- 3-8 nodes, 10 at most. Labels are names, not sentences.
- Every edge joins two existing ids. In flowchart, process, tree, er, concept_map,
  architecture, mindmap and sequence diagrams every node has an edge.
- Relationships must be technically correct. ER: "entity" nodes with PK/FK attributes,
  edges labelled with the relationship and cardinality. Flowchart: "terminal" for
  start/end, "decision" for branches with "yes"/"no" edges.
- sequence: nodes = participants left to right; edges = messages in time order, each
  labelled. timeline: nodes in time order, date in "detail". layered: nodes top layer
  to bottom. cycle: nodes in order, edges between consecutive states.
- Use "group" so tiers or roles are visually distinct.
"""

IMAGE_SPEC = """
IMAGES ARE REQUESTS, NEVER URLS
"image" = {{"subject": "exactly what must be visible", "search": ["1-3 phrases for
an openly licensed image library"], "must_mention": ["1-4 words a correct result's
title must contain"], "kind": "photo|illustration"}}
Only real things: hardware, devices, instruments, historical machines or people.
"""

DETAIL_FOOTER = """
SPEAKER NOTES (every slide, 2-6 sentences, speaking voice): open with a transition
from the previous slide; say what the slide shows and what to explain; for a diagram,
the order to walk through it and what the arrows mean; one question to ask the class
with its expected answer where it fits. On a slide with a diagram end with: "Check the
diagram labels before class."

HONESTY: teach only the allocated topics. Leave out any figure, date or version you
are not sure of. Your own illustrative examples must read as examples.

THE AGREED OUTLINE (id | layout | topic | minutes | visual | heading | visual brief)
{outline}

Return ONLY valid JSON: {{"slides": [ one object per slide {first}-{last} with keys
"id", "layout", "heading", "topic", "minutes", "stage", "objective", "message",
"points", "definition", "steps", "problem", "result", "comparison", "code", "table",
"chart", "diagram", "image", "case", "questions", "misconceptions", "agenda",
"next_up", "speaker_notes" ]}}

{context}
"""


def detail_prompt(first: int, last: int, layouts: set[str], wants_diagram: bool,
                  wants_image: bool, outline: str, context: str) -> str:
    specs = "\n".join(LAYOUT_SPECS[name] for name in LAYOUT_SPECS if name in layouts)
    parts = [DETAIL_HEADER, specs + "\n"]
    if wants_diagram:
        parts.append(DIAGRAM_SPEC)
    if wants_image:
        parts.append(IMAGE_SPEC)
    parts.append(DETAIL_FOOTER)
    return "".join(parts).format(first=first, last=last, outline=outline,
                                 context=context)


REPAIR_SUFFIX = """

YOUR PREVIOUS ANSWER WAS REJECTED for these reasons. Fix every one of them and return
the complete corrected JSON, not a diff:
{problems}
"""
