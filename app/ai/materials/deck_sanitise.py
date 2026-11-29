"""Normalising a model's slide JSON before it is validated.

Run against real GPT-OSS 120B output, the first planner attempts failed validation
almost entirely on formatting noise, not on content: `null` where an empty list was
asked for, `"rectangle"` for the shape called `"box"`, a story stage word the schema
does not list, code returned as a bare string instead of an object, a slide id sent
as `"5"`. Each such failure cost a repair call, and on an 8,000-token-per-minute tier
a repair call is a minute of the teacher's wait.

So the unambiguous ones are fixed here, deterministically, and only problems with
the *content* — an ER diagram with no keys, a definition too long for the slide, an
edge to a node that does not exist — go back to the model.

Nothing here invents content. It renames, coerces types and drops values that are
empty. A field it cannot interpret is left alone for the validator to reject.
"""
import re

STAGES = {
    "open", "motivate", "prerequisite", "define", "explain", "visualise", "example",
    "apply", "misconception", "check", "summarise", "close",
}
STAGE_ALIASES = {
    "intro": "open", "introduce": "open", "introduction": "open", "hook": "motivate",
    "why": "motivate", "motivation": "motivate", "context": "motivate",
    "recap": "prerequisite", "review": "prerequisite", "prerequisites": "prerequisite",
    "definition": "define", "concept": "define", "explanation": "explain",
    "mechanism": "explain", "how": "explain", "visualize": "visualise",
    "visual": "visualise", "diagram": "visualise", "worked_example": "example",
    "demonstrate": "example", "demo": "example", "application": "apply",
    "applications": "apply", "real_world": "apply", "case": "apply",
    "mistake": "misconception", "mistakes": "misconception", "pitfall": "misconception",
    "question": "check", "quiz": "check", "assess": "check", "test": "check",
    "practice": "check", "summary": "summarise", "summarize": "summarise",
    "recapitulate": "summarise", "conclusion": "close", "closing": "close",
    "next": "close", "wrap_up": "close", "compare": "explain", "comparison": "explain",
}
SHAPES = {"box", "decision", "terminal", "data", "database", "document", "actor",
          "device", "cloud", "entity"}
SHAPE_ALIASES = {
    "rectangle": "box", "rect": "box", "process": "box", "square": "box",
    "rounded": "box", "component": "box", "module": "box", "node": "box",
    "diamond": "decision", "condition": "decision", "choice": "decision",
    "start": "terminal", "end": "terminal", "oval": "terminal", "pill": "terminal",
    "stadium": "terminal", "ellipse": "terminal", "input": "data", "output": "data",
    "io": "data", "parallelogram": "data", "cylinder": "database", "db": "database",
    "storage": "database", "store": "database", "table": "entity", "file": "document",
    "report": "document", "person": "actor", "user": "actor", "client": "actor",
    "human": "actor", "circle": "actor", "server": "device", "computer": "device",
    "router": "device", "switch": "device", "host": "device", "machine": "device",
    "hardware": "device", "internet": "cloud", "network": "cloud",
}
DIAGRAM_KINDS = {"flowchart", "architecture", "block", "process", "sequence", "er",
                 "network", "tree", "mindmap", "timeline", "concept_map", "layered",
                 "cycle"}
DIAGRAM_ALIASES = {
    "erd": "er", "entity_relationship": "er", "entity-relationship": "er",
    "schema": "er", "flow": "flowchart", "flow_chart": "flowchart",
    "algorithm": "flowchart", "hierarchy": "tree", "mind_map": "mindmap",
    "concept": "concept_map", "conceptmap": "concept_map", "stack": "layered",
    "layers": "layered", "lifecycle": "cycle", "state": "cycle",
    "state_machine": "cycle", "topology": "network", "pipeline": "process",
    "workflow": "process", "components": "block", "block_diagram": "block",
    "sequence_diagram": "sequence", "history": "timeline",
}
LIST_FIELDS = ("points", "steps", "questions", "misconceptions", "agenda")
TEXT_FIELDS = ("objective", "message", "definition", "problem", "result", "next_up",
               "speaker_notes")
OBJECT_FIELDS = ("comparison", "code", "table", "chart", "diagram", "image", "case")


def _key(value) -> str:
    return re.sub(r"[\s\-]+", "_", str(value).strip().lower())


def _int(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return value


def _empty(value) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def stage(value) -> str:
    key = _key(value) if value is not None else ""
    if key in STAGES:
        return key
    return STAGE_ALIASES.get(key, "explain")


def _guess_language(source: str) -> str:
    text = source.lower()
    if re.search(r"\b(select|insert into|create table|update|delete from)\b", text):
        return "sql"
    if re.search(r"^\s*(def |import |print\()", source, re.M):
        return "python"
    if "#include" in text or "printf(" in text:
        return "c"
    if "public static void" in source or "System.out" in source:
        return "java"
    if "console.log" in source or "function " in source:
        return "javascript"
    return "text"


def diagram(value):
    if not isinstance(value, dict):
        return value
    kind = _key(value.get("kind", ""))
    value["kind"] = kind if kind in DIAGRAM_KINDS else DIAGRAM_ALIASES.get(kind, kind)
    for name in ("title", "caption", "topology"):
        if _empty(value.get(name)):
            value[name] = None
    if value.get("topology") is not None:
        topology = _key(value["topology"])
        value["topology"] = topology if topology in {"star", "ring", "bus", "mesh",
                                                     "tree"} else None
    nodes = value.get("nodes") or []
    for node in nodes if isinstance(nodes, list) else []:
        if not isinstance(node, dict):
            continue
        if isinstance(node.get("id"), (int, float)):
            node["id"] = str(_int(node["id"]))
        if isinstance(node.get("id"), str):
            node["id"] = re.sub(r"[^A-Za-z0-9_\-]", "_", node["id"].strip())[:24]
        shape = _key(node.get("shape") or "box")
        node["shape"] = shape if shape in SHAPES else SHAPE_ALIASES.get(shape, "box")
        if node["shape"] == "entity" and value["kind"] != "er":
            node["shape"] = "box"
        if node.get("attributes") is None:
            node["attributes"] = []
        for name in ("detail", "group"):
            if _empty(node.get(name)):
                node[name] = None
    edges = value.get("edges")
    if edges is None:
        value["edges"] = []
    for edge in value.get("edges") or []:
        if not isinstance(edge, dict):
            continue
        for end in ("source", "target"):
            if isinstance(edge.get(end), (int, float)):
                edge[end] = str(_int(edge[end]))
            if isinstance(edge.get(end), str):
                edge[end] = re.sub(r"[^A-Za-z0-9_\-]", "_", edge[end].strip())[:24]
        for name in ("label", "cardinality"):
            if _empty(edge.get(name)):
                edge[name] = None
        if edge.get("style") not in ("solid", "dashed"):
            edge["style"] = "solid"
        if not isinstance(edge.get("directed"), bool):
            edge["directed"] = True
    return value


def code(value):
    if isinstance(value, str) and value.strip():
        return {"language": _guess_language(value), "source": value, "notes": [],
                "output": None}
    if isinstance(value, dict):
        if value.get("notes") is None:
            value["notes"] = []
        for note in value.get("notes") or []:
            if isinstance(note, dict):
                note["line"] = _int(note.get("line"))
        if _empty(value.get("language")) and isinstance(value.get("source"), str):
            value["language"] = _guess_language(value["source"])
        if _empty(value.get("output")):
            value["output"] = None
    return value


def chart(value):
    if not isinstance(value, dict):
        return value
    for series in value.get("series") or []:
        if isinstance(series, dict) and isinstance(series.get("values"), list):
            cleaned = []
            for v in series["values"]:
                if isinstance(v, str):
                    try:
                        v = float(v.replace(",", "").replace("%", ""))
                    except ValueError:
                        pass
                cleaned.append(v)
            series["values"] = cleaned
    for name in ("x_label", "y_label"):
        if _empty(value.get(name)):
            value[name] = None
    return value


def table(value):
    if not isinstance(value, dict):
        return value
    columns = value.get("columns") or []
    rows = value.get("rows") or []
    if isinstance(columns, list) and isinstance(rows, list):
        width = len(columns)
        fixed = []
        for row in rows:
            if not isinstance(row, list):
                fixed.append(row)
                continue
            cells = ["—" if _empty(c) else str(c) for c in row]
            # A short row is padded with a dash; a long one is left for the validator,
            # because dropping a cell would drop content.
            if len(cells) < width:
                cells += ["—"] * (width - len(cells))
            fixed.append(cells)
        value["rows"] = fixed
    if _empty(value.get("caption")):
        value["caption"] = None
    return value


def slide(item: dict) -> dict:
    """Normalise one slide dict in place and return it."""
    if "id" in item:
        item["id"] = _int(item["id"])
    for name in ("topic", "minutes"):
        if name in item:
            item[name] = _int(item[name])
    if "stage" in item:
        item["stage"] = stage(item["stage"])
    for name in LIST_FIELDS:
        value = item.get(name)
        if value is None:
            item[name] = []
        elif isinstance(value, str):
            item[name] = [value] if value.strip() else []
        elif isinstance(value, list):
            item[name] = [v for v in value if not _empty(v)]
    for name in TEXT_FIELDS:
        if _empty(item.get(name)):
            item[name] = None
    for name in OBJECT_FIELDS:
        value = item.get(name)
        if value in ({}, [], "") or value is None:
            item[name] = None
    if item.get("diagram") is not None:
        item["diagram"] = diagram(item["diagram"])
    if item.get("code") is not None:
        item["code"] = code(item["code"])
    if item.get("chart") is not None:
        item["chart"] = chart(item["chart"])
    if item.get("table") is not None:
        item["table"] = table(item["table"])
    for step in item.get("steps") or []:
        if isinstance(step, dict) and _empty(step.get("detail")):
            step["detail"] = None
    for entry in item.get("agenda") or []:
        if isinstance(entry, dict):
            entry["minutes"] = _int(entry.get("minutes"))
    if isinstance(item.get("image"), dict):
        for name in ("search", "must_mention"):
            if isinstance(item["image"].get(name), str):
                item["image"][name] = [item["image"][name]]
    return item


def outline(raw: dict) -> dict:
    """Normalise the outline's slides in place."""
    for item in raw.get("slides") or []:
        if not isinstance(item, dict):
            continue
        for name in ("id", "topic", "minutes"):
            if name in item:
                item[name] = _int(item[name])
        item["stage"] = stage(item.get("stage"))
        visual = _key(item.get("visual") or "none")
        item["visual"] = visual if visual in {"none", "diagram", "image", "chart",
                                              "table", "code"} else "none"
        for name in ("objective", "visual_brief"):
            if _empty(item.get(name)):
                item[name] = None
    return raw
