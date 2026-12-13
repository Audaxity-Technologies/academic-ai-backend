"""Normalising a model's slide JSON before it is validated.

Run against real GPT-OSS 120B output, the first planner attempts failed validation
almost entirely on formatting noise, not on content: `null` where an empty list was
asked for, `"rectangle"` for the shape called `"box"`, a story stage word the schema
does not list, code returned as a bare string instead of an object, a slide id sent
as `"5"`. Each such failure cost a repair call, and on an 8,000-token-per-minute tier
a repair call is a minute of the teacher's wait.

So the unambiguous ones are fixed here, deterministically, and only problems with
the *content* — an ER diagram with no keys, an edge to a node that does not exist —
go back to the model.

Over-long text used to go back to the model too, and that was wrong. A real deck for
"Greedy and Divide and Conquer" was thrown away twice over one heading of 72
characters against a cap of 70, and again over six headings of 71 to 78 — fifteen
finished slides discarded, two minutes of a teacher's wait, and a dead end, because
retrying produces headings of natural length again. The caps exist so a slide can be
read from the back row, and `fit_to_schema` enforces them by trimming at a word
boundary, which is what a designer would do. Every trim is recorded for the teacher.

Nothing here invents content. It renames, coerces types, drops values that are empty
and shortens values that are too long. A field it cannot interpret is left alone for
the validator to reject.
"""
import re
import types
import typing

from pydantic import BaseModel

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


# The item keys each list field's entries carry, when they are objects rather than
# plain strings. Used to tell "one entry sent unwrapped" from "a mapping of entries".
ITEM_KEYS = {
    "steps": {"title", "detail"},
    "misconceptions": {"belief", "reality"},
    "agenda": {"label", "minutes"},
}


# A text value inside an object the model wrapped when the schema wanted a string.
TEXT_KEYS = ("text", "question", "point", "title", "label", "value", "content")


def _flatten_text(value) -> str | None:
    """The string inside a value the model wrapped in a list or an object."""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        for key in TEXT_KEYS:
            if isinstance(value.get(key), str) and value[key].strip():
                return value[key]
        return None
    if isinstance(value, list):
        parts = [_flatten_text(v) for v in value]
        kept = [p for p in parts if p]
        return " ".join(kept) if kept else None
    return None


def _as_step(value, title_cap: int = 48) -> dict | None:
    """A step the model wrote as one string, split into the schema's two fields.

    "Compute the midpoint: m = (lo + hi) // 2" is a title and a detail written as
    one sentence. Splitting on the punctuation the model itself used keeps every
    word, where trimming to the title's cap would throw half of it away.
    """
    if isinstance(value, dict):
        return value
    text = _flatten_text(value)
    if not text:
        return None
    text = text.strip()
    if len(text) <= title_cap:
        return {"title": text, "detail": None}
    for mark in (": ", " - ", " \u2014 ", ". "):
        head, sep, tail = text.partition(mark)
        if sep and len(head) <= title_cap and tail.strip():
            return {"title": head.strip(), "detail": tail.strip()}
    cut = text[:title_cap].rsplit(" ", 1)[0] or text[:title_cap]
    return {"title": cut.strip(), "detail": text[len(cut):].strip() or None}


def _as_list(name: str, value: dict) -> list:
    """Reshape a list field the model sent as an object.

    Two shapes turn up from real output, and both are the same content in the wrong
    container, so neither needs a repair call:

        "agenda": {"label": "Recap", "minutes": 5}      -> one entry, unwrapped
        "agenda": {"Recap": 5, "Worked example": 20}    -> a mapping of entries

    Anything else is left alone for the validator. Nothing is invented: a mapping
    becomes entries only for `agenda`, where the schema's two fields say plainly
    what the key and the value are.
    """
    keys = ITEM_KEYS.get(name, set())
    if keys and keys & set(value):
        return [value]
    if name == "agenda" and value and all(
            isinstance(v, (int, float, str)) for v in value.values()):
        return [{"label": label, "minutes": minutes}
                for label, minutes in value.items() if not _empty(label)]
    if name in ("points", "questions") and value and all(
            isinstance(v, str) for v in value.values()):
        # {"1": "...", "2": "..."} — a list the model numbered by hand.
        return [v for _, v in sorted(value.items()) if not _empty(v)]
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
        elif isinstance(value, dict):
            item[name] = _as_list(name, value)
        elif isinstance(value, list):
            item[name] = [v for v in value if not _empty(v)]

    # Each of these turned up in real output and cost a repair call: steps written
    # as plain sentences, a question wrapped in an object, speaker notes returned
    # as a list of paragraphs. The content is right; only the container is wrong.
    item["steps"] = [s for s in (_as_step(v) for v in item.get("steps") or []) if s]
    for name in ("points", "questions"):
        flattened = [_flatten_text(v) for v in item.get(name) or []]
        item[name] = [v for v in flattened if v and v.strip()]
    if not isinstance(item.get("speaker_notes"), (str, type(None))):
        joined = _flatten_text(item["speaker_notes"])
        if joined:
            item["speaker_notes"] = joined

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


# ---- fitting text to the caps the slide can actually show ----------------------

ELLIPSIS = "\u2026"


def _unwrap(annotation):
    """The real type behind `X | None`, and the metadata carried with it."""
    meta = list(getattr(annotation, "__metadata__", ()))
    if meta:
        annotation = typing.get_args(annotation)[0]
    origin = typing.get_origin(annotation)
    if origin in (typing.Union, types.UnionType):
        for arg in typing.get_args(annotation):
            if arg is type(None):
                continue
            inner, inner_meta = _unwrap(arg)
            return inner, meta + inner_meta
    return annotation, meta


def _cap(metadata) -> int | None:
    for entry in metadata:
        limit = getattr(entry, "max_length", None)
        if limit:
            return limit
    return None


def _shorten(value: str, limit: int) -> str:
    """Trim to `limit` at a word boundary, marking that something was cut.

    The mark matters: a teacher reading "...the maximum subarray sum in linear" needs
    to see that the sentence was cut rather than written that way.
    """
    value = value.strip()
    if len(value) <= limit:
        return value
    cut = value[: limit - 1].rstrip()
    spaced = cut.rsplit(" ", 1)[0] if " " in cut[limit // 2:] else cut
    return (spaced.rstrip(" ,;:-") or cut) + ELLIPSIS


def _fit(value, annotation, metadata, trail: str, trims: list[str]):
    inner, meta = _unwrap(annotation)
    meta = list(metadata) + meta
    if isinstance(value, str):
        limit = _cap(meta)
        if limit and len(value.strip()) > limit:
            trims.append(f"{trail} shortened from {len(value.strip())} to {limit} "
                         "characters")
            return _shorten(value, limit)
        return value
    if isinstance(value, list):
        limit = _cap(meta)
        args = typing.get_args(inner)
        item_type = args[0] if args else None
        fitted = [
            _fit(item, item_type, (), f"{trail}[{i}]", trims) if item_type else item
            for i, item in enumerate(value)
        ]
        if limit and len(fitted) > limit:
            trims.append(f"{trail} cut from {len(fitted)} to {limit} entries")
            fitted = fitted[:limit]
        return fitted
    if isinstance(value, dict) and isinstance(inner, type) \
            and issubclass(inner, BaseModel):
        return fit_to_schema(value, inner, trail, trims)
    return value


def fit_to_schema(data: dict, model: type[BaseModel], trail: str = "",
                  trims: list[str] | None = None) -> dict:
    """Shorten any text or list in `data` that exceeds what `model` allows.

    The caps are read from the schema itself, so they cannot drift out of step with
    it. Only fields the model declares are touched; anything else is left for the
    validator, which is still the thing that decides what is valid.
    """
    if trims is None:
        trims = []
    if not isinstance(data, dict):
        return data
    for name, field in model.model_fields.items():
        if name not in data or data[name] is None:
            continue
        where = f"{trail}.{name}" if trail else name
        data[name] = _fit(data[name], field.annotation, field.metadata, where, trims)
    return data


def fit_slides(raw: dict, model: type[BaseModel]) -> list[str]:
    """Fit every slide in an outline or plan. Returns what was shortened."""
    trims: list[str] = []
    for item in raw.get("slides") or []:
        if isinstance(item, dict):
            where = f"slide {item.get('id', '?')}"
            fit_to_schema(item, model, where, trims)
    return trims
