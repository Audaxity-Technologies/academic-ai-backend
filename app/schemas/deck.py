"""The structured slide plan a deck is rendered from (format "deck-2").

The previous deck contract let a slide carry a heading, five bullets and a sentence
describing a drawing. The renderer could therefore only ever draw a heading and five
bullets, and every deck came out as fifteen identical slides with the bottom half
empty. This contract lets a slide carry what a lecture actually needs — a diagram as
nodes and edges, a table, a chart, code with its output, a worked example's steps, a
side-by-side comparison, a requested image — so the renderer has something to draw.

It is produced in two passes, both validated here:

1. `DeckOutline` — the story. One entry per slide with its purpose in the lecture,
   its layout, its claim heading, the syllabus topic it serves, its minutes and the
   kind of visual it needs. Checked for topic coverage, layout variety and visual
   density before any slide is written in detail.
2. `DeckPlan` — the full slides. Each layout declares the fields it requires and the
   validator refuses a slide that names a layout without supplying its content, so a
   "comparison" with no comparison never reaches the renderer.

Diagrams are data, not code. The model never writes Mermaid or Graphviz text; it
names nodes and the relationships between them, the validator proves every edge
joins two nodes that exist, and `app.ai.materials.diagrams` lays them out and draws
them deterministically. A diagram with a dangling edge is a wrong diagram, and a
wrong diagram on a projector is worse than none.

Every bound is about a lecture hall. Labels are short because they are read from the
back row; node counts are capped because a twenty-box diagram is unreadable at any
size.
"""
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

FORMAT = "deck-2"


def _text(max_length: int, min_length: int = 1):
    return Annotated[str, StringConstraints(strip_whitespace=True,
                                            min_length=min_length,
                                            max_length=max_length)]


Heading = _text(70)
Short = _text(40)
Point = _text(90)
Sentence = _text(160)
Paragraph = _text(320)


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# Where a slide sits in the lecture's story. Shown to nobody; it is what lets the
# outline be checked for an arc rather than a list.
Stage = Literal[
    "open", "motivate", "prerequisite", "define", "explain", "visualise", "example",
    "apply", "misconception", "check", "summarise", "close",
]

Layout = Literal[
    "title",           # class number, title, course
    "roadmap",         # today's movements as a timeline with minutes
    "recap",           # where the last class left off
    "objectives",      # what a student can do afterwards
    "concept",         # one idea: definition, support, optional visual, takeaway
    "image_focus",     # a large educational image with annotations
    "diagram_focus",   # a large diagram with a caption
    "process",         # numbered stages with connectors
    "comparison",      # two things side by side, aspect by aspect
    "worked_example",  # problem, numbered steps, highlighted result
    "code",            # highlighted code, line notes, expected output
    "data",            # a chart from real or labelled-illustrative values
    "table",           # a structured table
    "case_study",      # scenario, problem, analysis, solution
    "question",        # questions put to the room
    "misconception",   # what students believe, and what is true
    "summary",         # the takeaways
    "closing",         # practice before next class, and what comes next
]

VisualKind = Literal["none", "diagram", "image", "chart", "table", "code"]


# ---- diagrams ------------------------------------------------------------------

DiagramKind = Literal[
    "flowchart", "architecture", "block", "process", "sequence", "er", "network",
    "tree", "mindmap", "timeline", "concept_map", "layered", "cycle",
]
NodeShape = Literal[
    "box", "decision", "terminal", "data", "database", "document", "actor",
    "device", "cloud", "entity",
]
NodeId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1,
                                          max_length=24, pattern=r"^[A-Za-z0-9_\-]+$")]


class DiagramNode(Strict):
    id: NodeId
    label: _text(40)
    # A second line under the label: a date on a timeline, a role in an architecture.
    detail: _text(60) | None = None
    shape: NodeShape = "box"
    # Nodes sharing a group share a colour, so a reader sees the tiers of an
    # architecture or the halves of a comparison without a legend.
    group: _text(24) | None = None
    # ER entities only: "PK emp_id", "FK dept_id", "name".
    attributes: list[_text(36)] = Field(default_factory=list, max_length=6)


class DiagramEdge(Strict):
    source: NodeId
    target: NodeId
    label: _text(30) | None = None
    # ER relationships: "1:N", "M:N", "1:1".
    cardinality: _text(8) | None = None
    style: Literal["solid", "dashed"] = "solid"
    directed: bool = True


class DiagramSpec(Strict):
    kind: DiagramKind
    title: _text(60) | None = None
    nodes: list[DiagramNode] = Field(min_length=2, max_length=10)
    edges: list[DiagramEdge] = Field(default_factory=list, max_length=14)
    # Network diagrams only: how the devices are arranged.
    topology: Literal["star", "ring", "bus", "mesh", "tree"] | None = None
    # Shown under the diagram: what to notice.
    caption: _text(140) | None = None

    @model_validator(mode="after")
    def edges_join_real_nodes(self) -> Self:
        ids = [node.id for node in self.nodes]
        if len(set(ids)) != len(ids):
            raise ValueError(f"diagram node ids must be unique, got {ids}")
        known = set(ids)
        for edge in self.edges:
            if edge.source not in known or edge.target not in known:
                raise ValueError(
                    f"diagram edge {edge.source}->{edge.target} names a node that does "
                    f"not exist; nodes are {sorted(known)}"
                )
            if edge.source == edge.target and self.kind != "sequence":
                raise ValueError(f"diagram edge {edge.source}->{edge.target} loops "
                                 "onto itself")
        # These kinds are read as a connected picture. A node with no edge in a
        # flowchart is a box floating in space, which means the model lost a step.
        if self.kind in ("flowchart", "process", "tree", "er", "concept_map",
                         "architecture", "mindmap", "sequence"):
            touched = {e.source for e in self.edges} | {e.target for e in self.edges}
            loose = known - touched
            if loose:
                raise ValueError(f"{self.kind} diagram has unconnected nodes: "
                                 f"{sorted(loose)}")
        if self.kind == "er" and not any(node.attributes for node in self.nodes):
            raise ValueError("an er diagram needs attributes on its entities")
        return self


# ---- other visual blocks -------------------------------------------------------

class ImageRequest(Strict):
    """An image the renderer should find. The model asks; it never supplies a URL.

    Retrieval searches openly licensed sources and only accepts a result whose own
    title or description contains one of `must_mention`. When nothing qualifies the
    slide is rendered without it, which is better than an unrelated picture.
    """

    subject: _text(140)
    search: list[_text(60)] = Field(min_length=1, max_length=3)
    must_mention: list[_text(30)] = Field(min_length=1, max_length=4)
    kind: Literal["photo", "illustration"] = "photo"


class Step(Strict):
    title: _text(48)
    detail: _text(130) | None = None


class ComparisonRow(Strict):
    aspect: _text(32)
    left: _text(80)
    right: _text(80)


class Comparison(Strict):
    left_title: _text(36)
    right_title: _text(36)
    rows: list[ComparisonRow] = Field(min_length=2, max_length=5)


class CodeNote(Strict):
    line: int = Field(ge=1, le=40)
    note: _text(90)


class CodeBlock(Strict):
    language: _text(20)
    source: Annotated[str, StringConstraints(min_length=1, max_length=1100)]
    notes: list[CodeNote] = Field(default_factory=list, max_length=4)
    output: Annotated[str, StringConstraints(max_length=400)] | None = None

    @model_validator(mode="after")
    def fits_on_a_slide(self) -> Self:
        lines = self.source.rstrip("\n").split("\n")
        if len(lines) > 16:
            raise ValueError(f"code has {len(lines)} lines; at most 16 fit on a "
                             "projected slide")
        if max(len(line) for line in lines) > 72:
            raise ValueError("a code line is longer than 72 characters; wrap it")
        for note in self.notes:
            if note.line > len(lines):
                raise ValueError(f"code note refers to line {note.line} but the code "
                                 f"has {len(lines)} lines")
        return self


class TableBlock(Strict):
    columns: list[_text(28)] = Field(min_length=2, max_length=6)
    rows: list[list[_text(60)]] = Field(min_length=1, max_length=7)
    caption: _text(140) | None = None

    @model_validator(mode="after")
    def rectangular(self) -> Self:
        for row in self.rows:
            if len(row) != len(self.columns):
                raise ValueError(f"table row has {len(row)} cells but there are "
                                 f"{len(self.columns)} columns")
        return self


class ChartSeries(Strict):
    name: _text(30)
    values: list[float] = Field(min_length=1, max_length=12)


class ChartBlock(Strict):
    kind: Literal["column", "bar", "line", "pie"]
    title: _text(60)
    categories: list[_text(24)] = Field(min_length=2, max_length=12)
    series: list[ChartSeries] = Field(min_length=1, max_length=3)
    x_label: _text(40) | None = None
    y_label: _text(40) | None = None
    # Where the numbers came from. "illustrative" is printed on the slide, because a
    # made-up number that looks measured gets copied into seventy notebooks.
    source: Literal["syllabus", "standard", "illustrative"]

    @model_validator(mode="after")
    def consistent(self) -> Self:
        for series in self.series:
            if len(series.values) != len(self.categories):
                raise ValueError(f"chart series '{series.name}' has "
                                 f"{len(series.values)} values for "
                                 f"{len(self.categories)} categories")
        if self.kind == "pie" and len(self.series) != 1:
            raise ValueError("a pie chart has exactly one series")
        if self.kind != "pie" and not (self.x_label and self.y_label):
            raise ValueError(f"a {self.kind} chart needs both axis labels")
        return self


class CaseStudy(Strict):
    scenario: _text(240)
    problem: _text(200)
    analysis: _text(240)
    solution: _text(240)


class Misconception(Strict):
    belief: _text(110)
    reality: _text(140)


class AgendaItem(Strict):
    label: _text(40)
    minutes: int = Field(ge=1, le=120)


# ---- the outline (pass one) ----------------------------------------------------

class OutlineSlide(Strict):
    id: int = Field(ge=1, le=40)
    stage: Stage
    layout: Layout
    heading: Heading
    # What a student should be able to do after this slide. One line.
    objective: _text(120) | None = None
    # 1-based index into the class's allocated syllabus topics; null for framing
    # slides (title, roadmap, objectives, summary, closing).
    topic: int | None = Field(default=None, ge=1, le=40)
    minutes: int = Field(ge=0, le=30)
    visual: VisualKind = "none"
    # What the visual must show, concretely enough to build it in pass two.
    visual_brief: _text(220) | None = None


class DeckOutline(Strict):
    title: Heading
    subtitle: _text(160) | None = None
    slides: list[OutlineSlide] = Field(min_length=6, max_length=34)


# ---- the full plan (pass two) --------------------------------------------------

# Which content each layout must carry. A layout without its content is refused.
REQUIRED: dict[str, tuple[str, ...]] = {
    "roadmap": ("agenda",),
    "recap": ("points",),
    "objectives": ("points",),
    "concept": ("definition",),
    "image_focus": ("image",),
    "diagram_focus": ("diagram",),
    "process": ("steps",),
    "comparison": ("comparison",),
    "worked_example": ("problem", "steps", "result"),
    "code": ("code",),
    "data": ("chart",),
    "table": ("table",),
    "case_study": ("case",),
    "question": ("questions",),
    "misconception": ("misconceptions",),
    "summary": ("points",),
    "closing": ("points",),
}


class PlanSlide(Strict):
    id: int = Field(ge=1, le=40)
    stage: Stage
    layout: Layout
    heading: Heading
    objective: _text(120) | None = None
    topic: int | None = Field(default=None, ge=1, le=40)
    minutes: int = Field(ge=0, le=30)

    # The one sentence that must survive the slide, shown as its takeaway.
    message: _text(130) | None = None
    points: list[Point] = Field(default_factory=list, max_length=5)
    definition: _text(220) | None = None
    steps: list[Step] = Field(default_factory=list, max_length=6)
    problem: _text(300) | None = None
    result: _text(160) | None = None
    comparison: Comparison | None = None
    code: CodeBlock | None = None
    table: TableBlock | None = None
    chart: ChartBlock | None = None
    diagram: DiagramSpec | None = None
    image: ImageRequest | None = None
    case: CaseStudy | None = None
    questions: list[_text(170)] = Field(default_factory=list, max_length=3)
    misconceptions: list[Misconception] = Field(default_factory=list, max_length=3)
    agenda: list[AgendaItem] = Field(default_factory=list, max_length=6)
    # Closing slide: what the next class covers.
    next_up: _text(170) | None = None

    # What the teacher says. The explanation lives here, not on the slide.
    speaker_notes: _text(1800, min_length=20)

    @model_validator(mode="after")
    def layout_has_its_content(self) -> Self:
        missing = [name for name in REQUIRED.get(self.layout, ())
                   if not getattr(self, name)]
        if missing:
            raise ValueError(f"slide {self.id} uses layout '{self.layout}' but is "
                             f"missing {', '.join(missing)}")
        if self.layout == "process" and len(self.steps) < 3:
            raise ValueError(f"slide {self.id} is a process with fewer than 3 steps")
        if self.layout == "worked_example" and len(self.steps) < 2:
            raise ValueError(f"slide {self.id} is a worked example with fewer than "
                             "2 steps")
        return self


class DeckPlan(Strict):
    format: Literal["deck-2"] = FORMAT
    title: Heading
    subtitle: _text(160) | None = None
    slides: list[PlanSlide] = Field(min_length=6, max_length=34)
    # Set by the server: what the pipeline did that the teacher should know about —
    # a requested image it could not find, minutes it rebalanced.
    notes: list[str] = Field(default_factory=list, max_length=60)
    # Set by the server: every retrieved image and its licence, by slide id.
    assets: list[dict] = Field(default_factory=list, max_length=40)
