"""Tests for the deck pipeline (format "deck-2").

Covers what can be proven without a model or a network:

- the plan schema refuses the decks that would render wrongly (dangling diagram
  edges, a layout without its content, code too long for a slide, inconsistent chart
  data);
- the sanitiser fixes the formatting noise real GPT-OSS output produced, and nothing
  more;
- the outline checks catch missing topics, a missing frame and monotony;
- pacing always adds up to the class length, including the decks that budgeted 84
  minutes for a 60-minute class;
- every diagram kind lays out inside its frame with no two nodes overlapping;
- every layout renders, nothing leaves the slide, and no text is set below the
  floor a projected slide can carry;
- image retrieval refuses non-reusable licences and irrelevant results, and records
  attribution for what it uses;
- the planner, run against a stub model, assembles a valid plan;
- a deck in the previous format still renders through the same renderer.

The deck content below is test data written for these tests. It is not presented as
model output anywhere in the product.
"""
import io
import json
from itertools import combinations

import httpx
import pytest
from PIL import Image
from pptx import Presentation
from pptx.util import Emu, Inches
from pydantic import ValidationError

from app.ai.materials import deck_planner, deck_sanitise, diagrams, images
from app.ai.materials import design as d
from app.ai.materials.ppt_builder import build_deck
from app.schemas.class_material import DeckSpec
from app.schemas.deck import (
    ChartBlock, CodeBlock, DeckOutline, DeckPlan, DiagramSpec, PlanSlide,
)

NOTES = "Walk through this slide, then ask the class what they expect next."


def _slide(**fields):
    base = {"id": 1, "stage": "explain", "layout": "concept", "heading":
            "Keys link rows across tables", "minutes": 4, "speaker_notes": NOTES}
    base.update(fields)
    return base


# ---- schema ------------------------------------------------------------------------

def test_diagram_rejects_edge_to_missing_node():
    with pytest.raises(ValidationError, match="does not exist"):
        DiagramSpec(kind="flowchart", nodes=[{"id": "a", "label": "A"},
                                             {"id": "b", "label": "B"}],
                    edges=[{"source": "a", "target": "c"}])


def test_diagram_rejects_unconnected_node_in_flowchart():
    with pytest.raises(ValidationError, match="unconnected"):
        DiagramSpec(kind="flowchart", nodes=[{"id": "a", "label": "A"},
                                             {"id": "b", "label": "B"},
                                             {"id": "c", "label": "C"}],
                    edges=[{"source": "a", "target": "b"}])


def test_er_diagram_needs_attributes():
    with pytest.raises(ValidationError, match="attributes"):
        DiagramSpec(kind="er", nodes=[{"id": "a", "label": "Employee"},
                                      {"id": "b", "label": "Department"}],
                    edges=[{"source": "a", "target": "b"}])


def test_layout_without_its_content_is_refused():
    with pytest.raises(ValidationError, match="missing comparison"):
        PlanSlide(**_slide(layout="comparison"))
    with pytest.raises(ValidationError, match="fewer than 3 steps"):
        PlanSlide(**_slide(layout="process", steps=[{"title": "One"}, {"title": "Two"}]))


def test_code_must_fit_a_slide():
    with pytest.raises(ValidationError, match="16 fit"):
        CodeBlock(language="python", source="\n".join(f"x{i} = {i}" for i in range(20)))
    with pytest.raises(ValidationError, match="line 9"):
        CodeBlock(language="python", source="a = 1\nb = 2", notes=[{"line": 9,
                                                                     "note": "n"}])


def test_chart_data_must_be_consistent_and_labelled():
    with pytest.raises(ValidationError, match="values for"):
        ChartBlock(kind="column", title="T", categories=["a", "b"], x_label="x",
                   y_label="y", source="illustrative",
                   series=[{"name": "s", "values": [1]}])
    with pytest.raises(ValidationError, match="axis labels"):
        ChartBlock(kind="line", title="T", categories=["a", "b"], source="standard",
                   series=[{"name": "s", "values": [1, 2]}])


# ---- sanitiser ---------------------------------------------------------------------

def test_sanitiser_fixes_formatting_noise_seen_in_real_output():
    raw = {"id": "5", "stage": "mechanism", "layout": "diagram_focus", "points": None,
           "steps": None, "questions": None, "misconceptions": None, "agenda": None,
           "code": None, "definition": "", "speaker_notes": NOTES, "heading": "H",
           "minutes": "4", "topic": 1,
           "diagram": {"kind": "ERD", "nodes": [
               {"id": "emp", "label": "Employee", "shape": "rectangle",
                "attributes": None},
               {"id": "dept", "label": "Department", "shape": "table",
                "attributes": ["PK dept_id"]}],
               "edges": [{"source": "emp", "target": "dept", "label": "",
                          "style": "bold"}]}}
    item = deck_sanitise.slide(raw)
    assert item["id"] == 5 and item["minutes"] == 4
    assert item["stage"] == "explain"
    assert item["points"] == [] and item["definition"] is None
    diagram = item["diagram"]
    assert diagram["kind"] == "er"
    assert diagram["nodes"][0]["shape"] == "box"
    assert diagram["nodes"][1]["shape"] == "entity"
    assert diagram["nodes"][0]["attributes"] == []
    assert diagram["edges"][0]["label"] is None
    assert diagram["edges"][0]["style"] == "solid"


def test_sanitiser_wraps_bare_code_and_never_invents_content():
    item = deck_sanitise.slide({"code": "SELECT name FROM emp;", "points": "only one"})
    assert item["code"]["language"] == "sql"
    assert item["code"]["source"] == "SELECT name FROM emp;"
    assert item["points"] == ["only one"]
    assert deck_sanitise.slide({"code": ""})["code"] is None


# ---- outline checks and pacing -----------------------------------------------------

def _outline(slides):
    return DeckOutline(title="Relations beat files", slides=slides)


def _o(i, layout, topic=None, visual="none", minutes=4):
    return {"id": i, "stage": "explain", "layout": layout, "heading": f"Claim {i}",
            "topic": topic, "minutes": minutes, "visual": visual}


def test_outline_flags_missing_topic_and_recap_without_previous():
    outline = _outline([_o(1, "title"), _o(2, "roadmap"), _o(3, "recap"),
                        _o(4, "concept", 1, "diagram"), _o(5, "summary"),
                        _o(6, "closing")])
    hard, _ = deck_planner.check_outline(outline, topic_count=2, has_previous=False)
    assert any("topics [2]" in p for p in hard)
    assert any("recap" in p for p in hard)


def test_outline_flags_monotony_as_soft():
    outline = _outline([_o(1, "title"), _o(2, "roadmap"), _o(3, "concept", 1, "diagram"),
                        _o(4, "concept", 1), _o(5, "concept", 1), _o(6, "summary"),
                        _o(7, "closing")])
    hard, soft = deck_planner.check_outline(outline, topic_count=1, has_previous=False)
    assert not hard
    assert any("consecutive" in p for p in soft)


@pytest.mark.parametrize("minutes", [[1, 3, 4, 5, 8, 6, 7, 9, 12, 9, 6, 7, 3, 4],
                                     [1, 2, 2, 3, 3, 3, 3, 2, 2, 2, 2, 2],
                                     [0, 0, 0, 0, 0, 0, 0, 0]])
def test_pacing_always_fills_the_class_exactly(minutes):
    layouts = ["title"] + ["concept"] * (len(minutes) - 1)
    fitted = deck_planner.normalise_minutes(minutes, layouts, 60)
    assert sum(fitted) == 60
    assert fitted[0] == 1
    assert min(fitted) >= 1


# ---- diagrams ----------------------------------------------------------------------

def _spec(kind, n=6, **extra):
    nodes = [{"id": f"n{i}", "label": f"Component {i}", "detail": "role",
              "group": "core" if i % 2 else "edge"} for i in range(n)]
    edges = [{"source": f"n{i}", "target": f"n{i + 1}", "label": "uses"}
             for i in range(n - 1)]
    if kind == "er":
        for node in nodes:
            node.update(shape="entity", attributes=["PK id", "name", "FK other_id"])
        for edge in edges:
            edge["cardinality"] = "1:N"
    if kind == "tree":
        edges = [{"source": "n0", "target": f"n{i}"} for i in range(1, n)]
    return DiagramSpec(kind=kind, nodes=nodes[:n], edges=edges, **extra)


DIAGRAM_CASES = [
    ("flowchart", {}), ("architecture", {}), ("block", {}), ("process", {}),
    ("sequence", {}), ("er", {}), ("tree", {}), ("mindmap", {}), ("timeline", {}),
    ("concept_map", {}), ("layered", {}), ("cycle", {}),
    ("network", {"topology": "star"}), ("network", {"topology": "ring"}),
    ("network", {"topology": "bus"}), ("network", {"topology": "mesh"}),
]


@pytest.mark.parametrize("kind,extra", DIAGRAM_CASES)
def test_every_diagram_kind_fits_its_frame_without_overlap(kind, extra):
    prs = Presentation()
    prs.slide_width, prs.slide_height = d.SLIDE_W, d.SLIDE_H
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    n = 4 if kind == "er" else 6
    left, top, width, height = Inches(0.6), Inches(1.9), Inches(12.1), Inches(4.4)
    boxes = diagrams.draw_diagram(slide, _spec(kind, n, **extra), left, top, width,
                                  height)
    assert len(boxes) == n
    slack = Inches(0.05)
    for box in boxes.values():
        assert box.left >= left - slack and box.top >= top - slack
        assert box.left + box.w <= left + width + slack
        assert box.top + box.h <= top + height + slack
    if kind not in ("layered",):  # bands are full-width by design, stacked
        for a, b in combinations(boxes.values(), 2):
            apart_x = a.left + a.w <= b.left + slack or b.left + b.w <= a.left + slack
            apart_y = a.top + a.h <= b.top + slack or b.top + b.h <= a.top + slack
            assert apart_x or apart_y, f"{kind}: two nodes overlap"


# ---- rendering ---------------------------------------------------------------------

def _every_layout_plan() -> DeckPlan:
    diagram = {"kind": "flowchart", "caption": "Follow the arrows from the query",
               "nodes": [{"id": "q", "label": "Query", "shape": "terminal"},
                         {"id": "p", "label": "Parser"},
                         {"id": "ok", "label": "Valid?", "shape": "decision"},
                         {"id": "e", "label": "Executor"},
                         {"id": "r", "label": "Error", "shape": "terminal"}],
               "edges": [{"source": "q", "target": "p"}, {"source": "p", "target": "ok"},
                         {"source": "ok", "target": "e", "label": "yes"},
                         {"source": "ok", "target": "r", "label": "no"}]}
    slides = [
        _slide(id=1, layout="title", stage="open"),
        _slide(id=2, layout="roadmap", agenda=[{"label": "Why tables", "minutes": 10},
                                               {"label": "Keys", "minutes": 20},
                                               {"label": "Joins", "minutes": 25}]),
        _slide(id=3, layout="recap", points=["Files duplicate data", "Updates drift"],
               message="Today: one fact, one place"),
        _slide(id=4, layout="objectives", points=["Define a primary key",
                                                  "Explain a foreign key",
                                                  "Write a two-table join"]),
        _slide(id=5, layout="concept", topic=1, definition="A primary key is a column "
               "whose value identifies exactly one row.", points=["Never null",
                                                                  "Never repeats"],
               message="Every table needs one", diagram=diagram),
        _slide(id=6, layout="diagram_focus", topic=1, diagram=diagram,
               points=["Parser checks syntax", "Executor reads tables"],
               message="Invalid queries never reach the data"),
        _slide(id=7, layout="process", topic=2, steps=[
            {"title": "Parse", "detail": "Check the SQL is well formed"},
            {"title": "Plan", "detail": "Choose an order for the joins"},
            {"title": "Execute", "detail": "Read rows and build the result"}],
            message="Planning decides the cost"),
        _slide(id=8, layout="comparison", topic=2, comparison={
            "left_title": "Flat file", "right_title": "Relational table", "rows": [
                {"aspect": "Duplication", "left": "Same fact many times",
                 "right": "Each fact stored once"},
                {"aspect": "Change", "left": "Edit every copy", "right": "Edit one row"}]},
            message="Relations remove update anomalies"),
        _slide(id=9, layout="worked_example", topic=2, problem="List each employee "
               "with their department name.", steps=[{"title": "Find the key",
                                                      "detail": "dept_id links them"},
                                                     {"title": "Join",
                                                      "detail": "Match equal ids"}],
               result="One row per employee, with the department name"),
        _slide(id=10, layout="code", topic=2, code={
            "language": "sql", "source": "SELECT e.name, d.name\nFROM emp e\n"
            "JOIN dept d ON e.dept_id = d.id;", "notes": [{"line": 3,
                                                           "note": "The join condition"}],
            "output": "Asha | Physics\nRavi | Chemistry"}),
        _slide(id=11, layout="table", topic=3, table={
            "columns": ["Operation", "Keyword", "Effect"],
            "rows": [["Read", "SELECT", "Returns rows"], ["Add", "INSERT", "Adds rows"]],
            "caption": "The four core statements"}),
        _slide(id=12, layout="data", topic=3, chart={
            "kind": "column", "title": "Rows compared", "categories": ["A", "B", "C"],
            "series": [{"name": "rows", "values": [10, 100, 1000]}],
            "x_label": "Table", "y_label": "Rows", "source": "illustrative"},
            points=["Growth is multiplicative"]),
        _slide(id=13, layout="case_study", topic=3, case={
            "scenario": "A college keeps marks in spreadsheets",
            "problem": "A student's name is spelled three ways",
            "analysis": "The same fact is stored in many files",
            "solution": "Store students once and refer to them by key"}),
        _slide(id=14, layout="question", questions=["What happens if two rows share a "
                                                    "primary key?",
                                                    "Why not use the name as a key?"]),
        _slide(id=15, layout="misconception", topic=3, misconceptions=[
            {"belief": "A foreign key must be unique",
             "reality": "Many rows may point to the same parent row"}],
            message="Unique on one side, repeated on the other"),
        _slide(id=16, layout="image_focus", topic=3, image={
            "subject": "A server rack", "search": ["server rack"],
            "must_mention": ["server"]}, points=["Rows live on disks like these"]),
        _slide(id=17, layout="summary", points=["Keys identify", "Keys link",
                                                "Joins combine"],
               message="One fact, one place"),
        _slide(id=18, layout="closing", points=["Draw the ER model for a library"],
               next_up="Normal forms: removing the remaining repetition"),
    ]
    return DeckPlan(title="Keys turn tables into a database", slides=slides)


def _all_shapes(slide):
    for shape in slide.shapes:
        yield shape


def test_every_layout_renders_inside_the_slide_with_readable_text(tmp_path):
    plan = _every_layout_plan()
    path = build_deck(plan, tmp_path / "deck.pptx", footer="Course · Class 1 of 30")
    prs = Presentation(str(path))
    assert len(prs.slides) == len(plan.slides)
    assert prs.slide_width == d.SLIDE_W and prs.slide_height == d.SLIDE_H
    tolerance = Emu(Inches(0.02))
    for index, slide in enumerate(prs.slides, start=1):
        for shape in _all_shapes(slide):
            if shape.width is None:
                continue
            left, top = min(shape.left, shape.left + shape.width), min(
                shape.top, shape.top + shape.height)
            right = max(shape.left, shape.left + shape.width)
            bottom = max(shape.top, shape.top + shape.height)
            assert left >= -tolerance and top >= -tolerance, f"slide {index}"
            assert right <= prs.slide_width + tolerance, f"slide {index} overflows right"
            assert bottom <= prs.slide_height + tolerance, f"slide {index} overflows"
            if shape.has_text_frame:
                for paragraph in shape.text_frame.paragraphs:
                    for run in paragraph.runs:
                        if run.font.size is not None and run.text.strip():
                            assert run.font.size.pt >= 11, (index, run.text)
        if index > 1:
            assert slide.has_notes_slide
            assert slide.notes_slide.notes_text_frame.text.strip()


def test_illustrative_chart_is_labelled_on_the_slide(tmp_path):
    path = build_deck(_every_layout_plan(), tmp_path / "deck.pptx")
    texts = [shape.text_frame.text for slide in Presentation(str(path)).slides
             for shape in slide.shapes if shape.has_text_frame]
    assert "Illustrative values" in texts


def test_previous_format_still_renders(tmp_path):
    old = DeckSpec(title="Old deck", slides=[
        {"layout": "title", "heading": "Old deck"},
        {"layout": "agenda", "heading": "Plan", "bullets": ["Keys - 10 min",
                                                          "Joins - 20 min"]},
        {"layout": "concept", "heading": "Keys identify rows",
         "bullets": ["A key is unique", "Never null"], "visual": "Draw two tables"},
        {"layout": "summary", "heading": "Done", "bullets": ["Keys matter"]},
    ])
    path = build_deck(old, tmp_path / "old.pptx")
    prs = Presentation(str(path))
    assert len(prs.slides) == 4
    notes = prs.slides[2].notes_slide.notes_text_frame.text
    assert "Draw two tables" in notes


# ---- images ------------------------------------------------------------------------

@pytest.mark.parametrize("name,ok", [
    ("CC BY-SA 4.0", True), ("CC BY 2.0", True), ("Public domain", True),
    ("CC0", True), ("CC BY-NC 2.0", False), ("CC BY-ND 3.0", False),
    ("Fair use", False), ("", False)])
def test_only_reusable_licences_are_accepted(name, ok):
    assert images.licence_ok(name) is ok


def test_irrelevant_results_are_refused():
    assert images.relevance("Woodworking router bit", "", ["network", "switch"]) == 0
    assert images.relevance("Cisco network switch", "", ["switch"]) > 0


def _png_bytes(w=900, h=600):
    buffer = io.BytesIO()
    Image.new("RGB", (w, h), (200, 210, 220)).save(buffer, format="PNG")
    return buffer.getvalue()


def _commons_transport(title, licence):
    def handler(request: httpx.Request):
        if request.url.host == "commons.wikimedia.org":
            return httpx.Response(200, json={"query": {"pages": {"1": {
                "index": 1, "title": f"File:{title}.png", "imageinfo": [{
                    "mime": "image/png", "width": 2000, "height": 1300,
                    "thumburl": "https://upload.example/thumb.png",
                    "descriptionurl": "https://commons.wikimedia.org/wiki/File:x",
                    "extmetadata": {"LicenseShortName": {"value": licence},
                                    "Artist": {"value": "<a>Jane Doe</a>"}}}]}}}})
        return httpx.Response(200, content=_png_bytes())
    return httpx.MockTransport(handler)


def _image_plan():
    plan = _every_layout_plan()
    return plan.model_copy(update={"slides": [s for s in plan.slides
                                              if s.layout in ("title", "image_focus",
                                                              "summary", "closing",
                                                              "roadmap", "recap")]})


def test_images_are_fetched_with_attribution(tmp_path):
    client = httpx.Client(transport=_commons_transport("Server rack in a data centre",
                                                       "CC BY-SA 4.0"))
    plan = images.fetch_images(_image_plan(), tmp_path, client=client)
    assert len(plan.assets) == 1
    asset = plan.assets[0]
    assert asset["author"] == "Jane Doe" and asset["licence"] == "CC BY-SA 4.0"
    assert (tmp_path / asset["file"]).exists()
    deck = build_deck(plan, tmp_path / "deck.pptx", asset_root=tmp_path)
    prs = Presentation(str(deck))
    # The credits slide is appended because an image was used.
    last = " ".join(s.text_frame.text for s in prs.slides[-1].shapes if s.has_text_frame)
    assert "Image credits" in last and "Jane Doe" in last
    pictures = [shape for slide in prs.slides for shape in slide.shapes
                if shape.shape_type == 13]
    assert len(pictures) == 1
    ratio = pictures[0].width / pictures[0].height
    assert abs(ratio - 900 / 600) < 0.02  # contain-fit: proportions kept


def test_non_reusable_image_is_not_used(tmp_path):
    client = httpx.Client(transport=_commons_transport("Server rack", "CC BY-NC 2.0"))
    plan = images.fetch_images(_image_plan(), tmp_path, client=client)
    assert plan.assets == []
    assert any("shown without it" in note for note in plan.notes)


# ---- planner with a stub model -----------------------------------------------------

class _Topic:
    def __init__(self, title):
        self.title, self.number = title, None


def test_planner_assembles_a_valid_plan_from_a_stub_model(monkeypatch):
    plan = _every_layout_plan()
    outline = {"title": plan.title, "slides": [
        {"id": s.id, "stage": s.stage, "layout": s.layout, "heading": s.heading,
         "topic": s.topic, "minutes": s.minutes,
         "visual": ("diagram" if s.diagram else "code" if s.code else
                    "table" if s.table else "chart" if s.chart else "none")}
        for s in plan.slides if s.layout not in ("recap", "image_focus")]}
    for k, item in enumerate(outline["slides"], start=1):
        item["id"] = k
    full = {s.layout: s.model_dump(mode="json") for s in plan.slides}

    def fake(prompt, **kwargs):
        if "This pass is the OUTLINE" in prompt:
            return json.loads(json.dumps(outline))
        first = int(prompt.split("CONTENT for slides ")[1].split(" ")[0])
        last = int(prompt.split("CONTENT for slides ")[1].split(" to ")[1].split(" ")[0])
        slides = []
        for item in outline["slides"][first - 1:last]:
            body = dict(full[item["layout"]])
            body.update(id=item["id"])
            slides.append(body)
        return {"slides": slides}

    monkeypatch.setattr(deck_planner.llm_client, "generate_content", fake)
    content, meta = deck_planner.plan_deck("CONTEXT", [_Topic("Keys"), _Topic("Joins"),
                                                       _Topic("SQL")], 60, False)
    result = DeckPlan.model_validate(content)
    assert sum(s.minutes for s in result.slides) == 60
    assert [s.id for s in result.slides] == list(range(1, len(result.slides) + 1))
    assert meta["prompt_version"] == "deck-2"


# ---- found on a real generated deck (CAP theorem, NoSQL course) -------------------

def test_a_five_step_flow_in_a_half_slide_keeps_whole_words():
    """Left to right, five steps left each node an inch wide: 'Replicati / on'."""
    spec = DiagramSpec(kind="flowchart", nodes=[
        {"id": "a", "label": "Client Write"}, {"id": "b", "label": "Fast Acknowledgment"},
        {"id": "c", "label": "Soft State Window"}, {"id": "d", "label": "Async Replication"},
        {"id": "e", "label": "Eventual Consistency"}],
        edges=[{"source": s, "target": t} for s, t in zip("abcd", "bcde")])
    width, height = d.span_w(7) - Inches(0.45), Inches(3.6)
    placed = diagrams._readable_layered(spec, 0, 0, width, height)
    assert diagrams._words_fit(spec, placed)


def test_points_that_cannot_fit_move_to_the_speaker_notes(tmp_path):
    """A list too long for the space ran under the takeaway bar, cut mid-sentence."""
    long_points = [f"Point {k}: every distributed data store must weigh this trade-off carefully"
                   for k in range(5)]
    base = _every_layout_plan()
    crowded = PlanSlide(**_slide(
        id=5, layout="concept", topic=1,
        heading="The CAP theorem limits distributed systems",
        definition="The CAP theorem states that any distributed data store can "
                   "simultaneously provide at most two of three guarantees: "
                   "Consistency, Availability, and Partition Tolerance, chosen "
                   "whenever the network splits.",
        points=long_points,
        message="A distributed store guarantees at most two of the three.",
        diagram={"kind": "flowchart",
                 "nodes": [{"id": "a", "label": "CAP"}, {"id": "b", "label": "CP"}],
                 "edges": [{"source": "a", "target": "b"}]}))
    index = next(k for k, item in enumerate(base.slides) if item.id == 5)
    plan = base.model_copy(update={"slides": base.slides[:index] + [crowded]
                                   + base.slides[index + 1:]})
    path = build_deck(plan, tmp_path / "deck.pptx")
    slide = Presentation(str(path)).slides[index]
    shown = " ".join(shape.text_frame.text for shape in slide.shapes if shape.has_text_frame)
    notes = slide.notes_slide.notes_text_frame.text
    assert "Point 0" in shown
    assert "Point 4" not in shown
    assert "Point 4" in notes and "no room on the slide" in notes
