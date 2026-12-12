"""Drawing a validated `DiagramSpec` as native PowerPoint shapes.

Why native shapes rather than a rendered image: the server has no Graphviz, Mermaid
or browser to depend on; native shapes look identical in PowerPoint and LibreOffice;
they stay crisp at any projector resolution; and a teacher can click a box and fix a
label, which no pasted PNG allows. The diagram is the model's *content* — nodes and
relationships — laid out here by fixed rules, so the same spec always produces the
same picture.

One layout per kind of picture:

- layered      flowchart, process, architecture, block, concept_map, er, tree,
               network "tree" — ranks by longest path, ordered to reduce crossings
- radial       mindmap; network "star"
- ring         cycle; network "ring" and "mesh"
- bus          network "bus"
- timeline     events on an axis, labels alternating above and below
- bands        layered stacks (OSI, memory hierarchy), top layer first
- lanes        sequence diagrams: participants, lifelines, messages in time order

Connectors are computed, not glued: each edge runs from the boundary of one shape to
the boundary of the other along the line between their centres, clipped to the true
outline of a box, diamond or ellipse, so arrowheads land on edges in every renderer.

`draw_diagram` returns the placed node boxes so tests can prove nothing overlaps and
nothing leaves its frame.
"""
import math
from collections import defaultdict, deque

from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt

from app.ai.materials import design as d
from app.schemas.deck import DiagramSpec

SHAPES = {
    "box": MSO_SHAPE.ROUNDED_RECTANGLE,
    "device": MSO_SHAPE.ROUNDED_RECTANGLE,
    "decision": MSO_SHAPE.DIAMOND,
    "terminal": MSO_SHAPE.FLOWCHART_TERMINATOR,
    "data": MSO_SHAPE.FLOWCHART_DATA,
    "database": MSO_SHAPE.CAN,
    "document": MSO_SHAPE.FLOWCHART_DOCUMENT,
    "actor": MSO_SHAPE.OVAL,
    "cloud": MSO_SHAPE.CLOUD,
    "entity": MSO_SHAPE.RECTANGLE,
}
CLIP = {"decision": "diamond", "actor": "ellipse", "cloud": "ellipse"}

# A diagram is read from the back of the room like everything else: labels start at
# 24pt and never drop below 15pt. Nodes are allowed to grow to fill the frame.
LABEL_MAX, LABEL_MIN = 24, 15
EDGE_LABEL_PT = 15
MAX_NODE_W, MAX_NODE_H = Inches(3.4), Inches(1.5)
CLEARANCE = Inches(0.12)


class Box:
    __slots__ = ("cx", "cy", "w", "h", "clip")

    def __init__(self, cx, cy, w, h, clip="rect"):
        self.cx, self.cy, self.w, self.h, self.clip = cx, cy, w, h, clip

    @property
    def left(self):
        return self.cx - self.w / 2

    @property
    def top(self):
        return self.cy - self.h / 2

    def edge_point(self, dx, dy, gap=0):
        """Where a ray from the centre in direction (dx, dy) leaves this shape."""
        if dx == 0 and dy == 0:
            return self.cx, self.cy
        hw, hh = self.w / 2 + gap, self.h / 2 + gap
        if self.clip == "ellipse":
            t = 1 / math.sqrt((dx / hw) ** 2 + (dy / hh) ** 2)
        elif self.clip == "diamond":
            t = 1 / (abs(dx) / hw + abs(dy) / hh)
        else:
            tx = hw / abs(dx) if dx else math.inf
            ty = hh / abs(dy) if dy else math.inf
            t = min(tx, ty)
        return self.cx + dx * t, self.cy + dy * t


# ---- colour by group ------------------------------------------------------------

def _groups(spec: DiagramSpec) -> dict[str, tuple]:
    order: list[str] = []
    for node in spec.nodes:
        key = node.group or ""
        if key not in order:
            order.append(key)
    # One group in the whole diagram reads better in the accent blue throughout.
    return {key: d.GROUP_PALETTE[i % len(d.GROUP_PALETTE)] for i, key in enumerate(order)}


# ---- layouts ----------------------------------------------------------------------

def _ranks(ids: list[str], edges: list[tuple[str, str]]) -> dict[str, int]:
    """Longest-path ranks over the graph with back edges ignored (cycles broken)."""
    out = defaultdict(list)
    for a, b in edges:
        out[a].append(b)
    state: dict[str, int] = {}
    forward: list[tuple[str, str]] = []

    def visit(node):
        state[node] = 1
        for nxt in out[node]:
            if state.get(nxt) == 1:
                continue  # back edge: part of a cycle, ignored for ranking
            forward.append((node, nxt))
            if nxt not in state:
                visit(nxt)
        state[node] = 2

    incoming = {b for _, b in edges}
    for node in [i for i in ids if i not in incoming] + ids:
        if node not in state:
            visit(node)
    rank = {i: 0 for i in ids}
    for _ in range(len(ids)):
        changed = False
        for a, b in forward:
            if rank[b] < rank[a] + 1:
                rank[b] = rank[a] + 1
                changed = True
        if not changed:
            break
    return rank


def _order(layers: list[list[str]], edges: list[tuple[str, str]]) -> list[list[str]]:
    """Barycentre ordering, a few sweeps each way, to reduce edge crossings."""
    neighbours = defaultdict(set)
    for a, b in edges:
        neighbours[a].add(b)
        neighbours[b].add(a)
    for sweep in range(6):
        indices = range(1, len(layers)) if sweep % 2 == 0 else range(len(layers) - 2, -1, -1)
        for i in indices:
            ref = layers[i - 1] if sweep % 2 == 0 else layers[i + 1]
            pos = {n: k for k, n in enumerate(ref)}

            def bary(node, current=layers[i]):
                linked = [pos[n] for n in neighbours[node] if n in pos]
                return sum(linked) / len(linked) if linked else current.index(node)

            layers[i] = sorted(layers[i], key=bary)
    return layers


def layered(spec: DiagramSpec, left, top, width, height, direction=None):
    ids = [n.id for n in spec.nodes]
    edges = [(e.source, e.target) for e in spec.edges]
    rank = _ranks(ids, edges)
    depth = max(rank.values()) + 1
    layers = [[i for i in ids if rank[i] == r] for r in range(depth)]
    layers = _order(layers, edges)
    widest = max(len(layer) for layer in layers)
    if direction is None:
        # The frame is wide, so prefer flowing left to right unless the graph is
        # much wider than it is deep.
        direction = "LR" if depth >= widest or depth <= 5 and widest <= 3 else "TB"
    boxes = {}
    if direction == "LR":
        slot_w, slot_h = width / depth, height / widest
        w = min(MAX_NODE_W, slot_w * 0.72)
        h = min(MAX_NODE_H, slot_h * 0.66, w * 0.6)
        for r, layer in enumerate(layers):
            offset = (height - len(layer) * slot_h) / 2
            for k, node in enumerate(layer):
                boxes[node] = (left + slot_w * (r + 0.5),
                               top + offset + slot_h * (k + 0.5), w, h)
    else:
        slot_w, slot_h = width / widest, height / depth
        w = min(MAX_NODE_W, slot_w * 0.8)
        h = min(MAX_NODE_H, slot_h * 0.6)
        for r, layer in enumerate(layers):
            offset = (width - len(layer) * slot_w) / 2
            for k, node in enumerate(layer):
                boxes[node] = (left + offset + slot_w * (k + 0.5),
                               top + slot_h * (r + 0.5), w, h)
    return boxes


def ring(spec: DiagramSpec, left, top, width, height, order=None):
    ids = order or [n.id for n in spec.nodes]
    n = len(ids)
    # Nodes on a ring get a fixed share of the frame rather than shrinking with the
    # count: six nodes at a sixth of the width could not hold a label and a detail.
    share = 0.26 if n <= 6 else 0.21
    w = min(MAX_NODE_W, width * share)
    h = min(MAX_NODE_H, height * (0.27 if n <= 6 else 0.22))
    rx, ry = (width - w) / 2, (height - h) / 2
    cx, cy = left + width / 2, top + height / 2
    boxes = {}
    for k, node in enumerate(ids):
        angle = -math.pi / 2 + 2 * math.pi * k / n
        boxes[node] = (cx + rx * math.cos(angle), cy + ry * math.sin(angle), w, h)
    return boxes


def radial(spec: DiagramSpec, left, top, width, height, centre=None):
    degree = defaultdict(int)
    for e in spec.edges:
        degree[e.source] += 1
        degree[e.target] += 1
    ids = [n.id for n in spec.nodes]
    centre = centre or max(ids, key=lambda i: (degree[i], -ids.index(i)))
    others = [i for i in ids if i != centre]
    w = min(MAX_NODE_W, width / 4.2)
    h = min(MAX_NODE_H * 0.9, height / 5)
    cx, cy = left + width / 2, top + height / 2
    rx, ry = (width - w) / 2, (height - h) / 2
    boxes = {centre: (cx, cy, w * 1.12, h * 1.15)}
    for k, node in enumerate(others):
        angle = -math.pi / 2 + 2 * math.pi * k / max(1, len(others))
        boxes[node] = (cx + rx * math.cos(angle), cy + ry * math.sin(angle), w, h)
    return boxes, centre


# ---- drawing primitives -----------------------------------------------------------

def _node(slide, node, box: Box, colours, label_pt):
    fill, border, text = colours
    shape_kind = SHAPES.get(node.shape, MSO_SHAPE.ROUNDED_RECTANGLE)
    shape = d.rect(slide, box.left, box.top, box.w, box.h, fill=fill, line=border,
                   line_w=1.5, shape=shape_kind,
                   radius=0.18 if shape_kind == MSO_SHAPE.ROUNDED_RECTANGLE else None)
    inset = Inches(0.05)
    shrink = 0.9
    if node.shape == "decision":
        inset = int(min(box.w, box.h) * 0.12)
        shrink = 0.62
    elif node.shape in ("database", "document", "data", "cloud", "actor"):
        inset = Inches(0.12)
        shrink = 0.78
    # The label always fits (it set the diagram's size). The detail line is
    # secondary: it steps down to 13pt and, if it still would spill out of the shape
    # over its neighbours, it is left off rather than drawn over them.
    detail, detail_pt = node.detail, max(14, label_pt - 4)
    if detail:
        inner_w, inner_h = int(box.w * shrink), box.h * shrink / 12700
        label_h = d.text_height([node.label], label_pt, inner_w)
        for size in (detail_pt, 13):
            if label_h + d.text_height([detail], size, inner_w) <= inner_h:
                detail_pt = size
                break
        else:
            detail = None
    d.label_shape(shape, node.label, size=label_pt, color=text, bold=True,
                  inset=inset, detail=detail, detail_size=detail_pt,
                  detail_color=d.SLATE)
    return shape


def _label_pt(spec: DiagramSpec, w, h) -> float:
    """One label size for the whole diagram, so it reads as one picture."""
    worst = LABEL_MAX
    for node in spec.nodes:
        shrink = 0.62 if node.shape == "decision" else (
            0.78 if node.shape in ("cloud", "data", "actor", "database") else 0.9)
        # Labels set the size; a node with a detail line keeps 40% of its height
        # for it. The detail itself adapts in `_node`, so one long detail line no
        # longer shrinks every label in the diagram.
        room = h * shrink * (0.6 if node.detail else 1.0)
        worst = min(worst, d.fit_size([node.label], int(w * shrink), int(room),
                                      LABEL_MAX, LABEL_MIN, spacing_ratio=0))
    return worst


def _edge_label(slide, x, y, text, color=d.SLATE):
    width = int(len(text) * EDGE_LABEL_PT * d.CHAR_W[d.FONT] * 12700 + Inches(0.22))
    height = Inches(0.34)
    shape = d.rect(slide, x - width / 2, y - height / 2, width, height, fill=d.PAPER,
                   shape=d.MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.4)
    d.label_shape(shape, text, size=EDGE_LABEL_PT, color=color, inset=0)


def _connect(slide, a: Box, b: Box, *, label=None, directed=True, dashed=False,
             offset=0.0, color=d.SLATE, label_at=0.5, labels=None):
    """Draw a straight edge. Its label is queued in `labels` when given, so it can be
    drawn after the nodes and never disappear behind one."""
    dx, dy = b.cx - a.cx, b.cy - a.cy
    length = math.hypot(dx, dy) or 1
    # Parallel edges in opposite directions are pushed apart, not drawn on top.
    ox, oy = -dy / length * offset, dx / length * offset
    ax, ay = a.edge_point(dx, dy)
    bx, by = b.edge_point(-dx, -dy, gap=Inches(0.02) if directed else 0)
    d.arrow(slide, ax + ox, ay + oy, bx + ox, by + oy, color=color, head=directed,
            dashed=dashed)
    if label:
        spot = (ax + (bx - ax) * label_at + ox, ay + (by - ay) * label_at + oy, label)
        if labels is None:
            _edge_label(slide, *spot)
        else:
            labels.append(spot)
    return (ax + ox, ay + oy), (bx + ox, by + oy)


def _segment_hits(x1, y1, x2, y2, box: Box, pad=CLEARANCE) -> bool:
    """Does the segment pass through `box` (grown by `pad`)? Liang-Barsky clipping."""
    left, right = box.left - pad, box.left + box.w + pad
    top, bottom = box.top - pad, box.top + box.h + pad
    dx, dy = x2 - x1, y2 - y1
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, x1 - left), (dx, right - x1), (-dy, y1 - top), (dy, bottom - y1)):
        if p == 0:
            if q < 0:
                return False
            continue
        t = q / p
        if p < 0:
            t0 = max(t0, t)
        else:
            t1 = min(t1, t)
        if t0 > t1:
            return False
    # Touching only at the very ends is the edge meeting its own nodes, not a crossing.
    return t1 - t0 > 0.02


def _route(slide, a: Box, b: Box, obstacles: list[Box], frame: tuple, *, label,
           directed, dashed, offset, labels):
    """Draw an edge, detouring above or below any node it would otherwise cross.

    A straight line between two nodes two ranks apart runs through whatever sits in
    the rank between them, which reads as a connection that does not exist. When that
    happens the edge is drawn as three straight segments around the obstacles, on
    whichever side is shorter and stays inside the frame.
    """
    dx, dy = b.cx - a.cx, b.cy - a.cy
    ax, ay = a.edge_point(dx, dy)
    bx, by = b.edge_point(-dx, -dy)
    blocking = [o for o in obstacles if _segment_hits(ax, ay, bx, by, o)]
    if not blocking:
        _connect(slide, a, b, label=label, directed=directed, dashed=dashed,
                 offset=offset, labels=labels)
        return
    frame_top, frame_bottom = frame
    above = min(o.top for o in blocking) - CLEARANCE * 2
    below = max(o.top + o.h for o in blocking) + CLEARANCE * 2
    options = [y for y in (above, below) if frame_top <= y <= frame_bottom]
    if not options:
        options = [above if abs(above - frame_top) < abs(below - frame_bottom) else below]
    lane = min(options, key=lambda y: abs(y - a.cy) + abs(y - b.cy))
    # Leave each node vertically, run along the lane, come back down to the target.
    start = a.edge_point(0, -1 if lane < a.cy else 1)
    end = b.edge_point(0, -1 if lane < b.cy else 1, gap=Inches(0.02) if directed else 0)
    points = [start, (start[0], lane), (end[0], lane), end]
    for k, ((x1, y1), (x2, y2)) in enumerate(zip(points, points[1:])):
        d.arrow(slide, x1, y1, x2, y2, color=d.SLATE, dashed=dashed,
                head=directed and k == len(points) - 2)
    if label:
        labels.append(((start[0] + end[0]) / 2, lane, label))


def _draw_graph(slide, spec, placed: dict[str, tuple], colours_by_node, frame=None):
    boxes = {}
    first = next(iter(placed.values()))
    label_pt = _label_pt(spec, first[2], first[3])
    for node in spec.nodes:
        cx, cy, w, h = placed[node.id]
        boxes[node.id] = Box(cx, cy, w, h, CLIP.get(node.shape, "rect"))
    if frame is None:
        frame = (min(b.top for b in boxes.values()) - Inches(0.4),
                 max(b.top + b.h for b in boxes.values()) + Inches(0.4))
    pairs = {(e.source, e.target) for e in spec.edges}
    labels: list[tuple] = []
    for edge in spec.edges:
        twin = (edge.target, edge.source) in pairs
        others = [box for node_id, box in boxes.items()
                  if node_id not in (edge.source, edge.target)]
        _route(slide, boxes[edge.source], boxes[edge.target], others, frame,
               label=edge.label, directed=edge.directed, dashed=edge.style == "dashed",
               offset=Inches(0.13) if twin else 0, labels=labels)
    # Three layers: lines, then nodes over the lines, then edge labels over both.
    for node in spec.nodes:
        _node(slide, node, boxes[node.id], colours_by_node[node.id], label_pt)
    placed_labels: list[Box] = []
    for x, y, text in labels:
        x, y = _clear_spot(x, y, text, list(boxes.values()) + placed_labels)
        _edge_label(slide, x, y, text)
        placed_labels.append(Box(x, y, _label_width(text), Inches(0.34)))
    return boxes


def _label_width(text: str) -> int:
    return int(len(text) * EDGE_LABEL_PT * d.CHAR_W[d.FONT] * 12700 + Inches(0.22))


def _clear_spot(x, y, text, avoid: list[Box]):
    """The nearest position to (x, y) where an edge label overlaps no node or label.

    On a ring the midpoint of a short chord sits almost inside its two nodes, which
    put "ring interval" on top of a node's text. Candidates step outward vertically
    then horizontally; if none is clear the original spot is kept.
    """
    w, h = _label_width(text), Inches(0.34)

    def clear(cx, cy):
        probe = Box(cx, cy, w, h)
        return not any(
            probe.left < o.left + o.w and o.left < probe.left + probe.w
            and probe.top < o.top + o.h and o.top < probe.top + probe.h
            for o in avoid)

    step_y, step_x = Inches(0.4), Inches(0.6)
    for dx, dy in ((0, 0), (0, -1), (0, 1), (-1, 0), (1, 0), (0, -2), (0, 2),
                   (-1, -1), (1, -1), (-1, 1), (1, 1), (-2, 0), (2, 0)):
        cx, cy = x + dx * step_x, y + dy * step_y
        if clear(cx, cy):
            return cx, cy
    return x, y


# ---- kind-specific renderers --------------------------------------------------------

def _timeline(slide, spec, left, top, width, height, colours):
    n = len(spec.nodes)
    axis_y = top + height / 2
    d.arrow(slide, left, axis_y, left + width, axis_y, color=d.NAVY, weight=3)
    slot = width / n
    w = min(MAX_NODE_W, slot * 0.92)
    h = min(Inches(1.35), height / 2 - Inches(0.45))
    texts = []
    for node in spec.nodes:
        texts += [node.label, node.detail or ""]
    label_pt = d.fit_size([max((nd.label for nd in spec.nodes), key=len)], int(w),
                          int(h * 0.55), LABEL_MAX, LABEL_MIN)
    boxes = {}
    for k, node in enumerate(spec.nodes):
        cx = left + slot * (k + 0.5)
        fill, border, text = colours[node.id]
        dot = Inches(0.26)
        d.rect(slide, cx - dot / 2, axis_y - dot / 2, dot, dot, fill=border,
               line=d.PAPER, line_w=2, shape=MSO_SHAPE.OVAL)
        above = k % 2 == 0
        box_top = axis_y - Inches(0.3) - h if above else axis_y + Inches(0.3)
        d.arrow(slide, cx, axis_y + (-dot / 2 if above else dot / 2), cx,
                box_top + (h if above else 0), color=border, weight=1.25, head=False)
        shape = d.rect(slide, cx - w / 2, box_top, w, h, fill=fill, line=border,
                       shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.12)
        frame = shape.text_frame
        frame.vertical_anchor = MSO_ANCHOR.MIDDLE
        for side in ("margin_left", "margin_right", "margin_top", "margin_bottom"):
            setattr(frame, side, int(Inches(0.06)))
        if node.detail:
            d.write(frame, node.detail, size=label_pt, bold=True, color=border,
                    align=PP_ALIGN.CENTER)
            d.write(frame, node.label, size=max(LABEL_MIN, label_pt - 2), color=text,
                    align=PP_ALIGN.CENTER, first=False)
        else:
            d.write(frame, node.label, size=label_pt, bold=True, color=text,
                    align=PP_ALIGN.CENTER)
        boxes[node.id] = Box(cx, box_top + h / 2, w, h)
    return boxes


def _bands(slide, spec, left, top, width, height, colours):
    n = len(spec.nodes)
    gap = Inches(0.1)
    h = min(Inches(1.0), (height - gap * (n - 1)) / n)
    total = n * h + (n - 1) * gap
    y = top + (height - total) / 2
    label_w = width * 0.36
    label_pt = d.fit_size([max((nd.label for nd in spec.nodes), key=len)],
                          int(label_w - Inches(0.3)), int(h), 22, 13)
    detail_pt = d.fit_size([nd.detail or "" for nd in spec.nodes][:1] or [""],
                           int(width - label_w - Inches(0.4)), int(h), 18, 12)
    boxes = {}
    for k, node in enumerate(spec.nodes):
        fill, border, text = colours[node.id]
        band = d.rect(slide, left, y, width, h, fill=fill, line=border,
                      shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.12)
        no_text = band.text_frame
        no_text.text = ""
        _, frame = d.textbox(slide, left + Inches(0.25), y, label_w - Inches(0.25), h,
                             anchor=MSO_ANCHOR.MIDDLE)
        d.write(frame, node.label, size=label_pt, bold=True, color=text)
        if node.detail:
            _, frame = d.textbox(slide, left + label_w, y, width - label_w - Inches(0.25),
                                 h, anchor=MSO_ANCHOR.MIDDLE)
            d.write(frame, node.detail, size=detail_pt, color=d.INK)
        boxes[node.id] = Box(left + width / 2, y + h / 2, width, h)
        y += h + gap
    return boxes


def _lanes(slide, spec, left, top, width, height, colours):
    """Sequence diagram: participants across the top, messages down in time order."""
    n = len(spec.nodes)
    slot = width / n
    w = min(MAX_NODE_W, slot * 0.8)
    head_h = Inches(0.75)
    label_pt = d.fit_size([max((nd.label for nd in spec.nodes), key=len)], int(w),
                          int(head_h), 20, 12)
    x_of, boxes = {}, {}
    for k, node in enumerate(spec.nodes):
        cx = left + slot * (k + 0.5)
        x_of[node.id] = cx
        fill, border, text = colours[node.id]
        shape = d.rect(slide, cx - w / 2, top, w, head_h, fill=fill, line=border,
                       line_w=1.5, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.15)
        d.label_shape(shape, node.label, size=label_pt, color=text, bold=True)
        line = d.arrow(slide, cx, top + head_h, cx, top + height, color=d.LINE,
                       weight=1.5, head=False, dashed=True)
        line.line.color.rgb = border
        boxes[node.id] = Box(cx, top + head_h / 2, w, head_h)
    messages = spec.edges
    step = (height - head_h - Inches(0.2)) / max(1, len(messages))
    for k, edge in enumerate(messages):
        y = top + head_h + Inches(0.1) + step * (k + 0.6)
        x1, x2 = x_of[edge.source], x_of[edge.target]
        if edge.source == edge.target:
            loop = Inches(0.45)
            d.arrow(slide, x1, y - step * 0.2, x1 + loop, y - step * 0.2, head=False)
            d.arrow(slide, x1 + loop, y - step * 0.2, x1 + loop, y + step * 0.2,
                    head=False)
            d.arrow(slide, x1 + loop, y + step * 0.2, x1, y + step * 0.2)
            if edge.label:
                _edge_label(slide, x1 + loop + Inches(0.9), y, edge.label)
            continue
        d.arrow(slide, x1, y, x2, y, color=d.INK, weight=1.75,
                dashed=edge.style == "dashed")
        if edge.label:
            # Label just above the arrow, centred, numbered so the order is explicit.
            text = f"{k + 1}. {edge.label}"
            lw = int(len(text) * EDGE_LABEL_PT * d.CHAR_W[d.FONT] * 12700 + Inches(0.2))
            _, frame = d.textbox(slide, (x1 + x2) / 2 - lw / 2, y - Inches(0.36), lw,
                                 Inches(0.32))
            d.write(frame, text, size=EDGE_LABEL_PT, color=d.INK, align=PP_ALIGN.CENTER)
    return boxes


def _er(slide, spec, left, top, width, height, colours):
    """ER diagram: entities as header-plus-attributes tables, cardinality at the ends."""
    placed = layered(spec, left, top, width, height, direction="LR"
                     if len(spec.nodes) <= 4 else None)
    boxes = {}
    max_attrs = max(len(n.attributes) for n in spec.nodes)
    # Entities are tables a class reads column by column, so they get room: wide
    # enough for "FK department_id" at 18pt, tall enough for one row per attribute.
    attr_pt = 19 if max_attrs <= 4 else 16
    row_h = Pt(attr_pt * 1.45)
    header_h = Inches(0.6)
    slot = width / max(1, len({round(p[0]) for p in placed.values()}))
    for node in spec.nodes:
        cx, cy, w, _ = placed[node.id]
        w = min(Inches(3.8), max(Inches(2.6), slot * 0.62))
        h = header_h + row_h * max(1, len(node.attributes)) + Inches(0.16)
        boxes[node.id] = Box(cx, cy, w, h)
    # Keep entities inside the frame vertically.
    for box in boxes.values():
        box.cy = min(max(box.cy, top + box.h / 2), top + height - box.h / 2)
    for edge in spec.edges:
        a, b = boxes[edge.source], boxes[edge.target]
        (ax, ay), (bx, by) = _connect(slide, a, b, label=edge.label, directed=False,
                                      color=d.NAVY)
        if edge.cardinality and ":" in edge.cardinality:
            near, far = (part.strip() for part in edge.cardinality.split(":", 1))
            for text, (px, py), (qx, qy) in ((near, (ax, ay), (bx, by)),
                                             (far, (bx, by), (ax, ay))):
                length = math.hypot(qx - px, qy - py) or 1
                ux, uy = (qx - px) / length, (qy - py) / length
                x = px + ux * Inches(0.32) - uy * Inches(0.22)
                y = py + uy * Inches(0.32) + ux * Inches(0.22)
                _, frame = d.textbox(slide, x - Inches(0.25), y - Inches(0.18),
                                     Inches(0.5), Inches(0.36), anchor=MSO_ANCHOR.MIDDLE)
                d.write(frame, text, size=16, bold=True, color=d.ACCENT,
                        align=PP_ALIGN.CENTER)
    for node in spec.nodes:
        box = boxes[node.id]
        body = d.rect(slide, box.left, box.top, box.w, box.h, fill=d.PAPER,
                      line=d.NAVY, line_w=1.75)
        body.text_frame.text = ""
        head = d.rect(slide, box.left, box.top, box.w, header_h, fill=d.NAVY)
        d.label_shape(head, node.label, size=21, color=d.PAPER, bold=True)
        _, frame = d.textbox(slide, box.left + Inches(0.18), box.top + header_h +
                             Inches(0.08), box.w - Inches(0.26), box.h - header_h,
                             anchor=MSO_ANCHOR.TOP)
        for k, attribute in enumerate(node.attributes or [node.detail or ""]):
            key = attribute.split()[0].upper() if attribute.split() else ""
            paragraph = frame.paragraphs[0] if k == 0 else frame.add_paragraph()
            # Exact line pitch, so the box height computed above is the height drawn.
            paragraph.line_spacing = row_h
            paragraph.space_after = 0
            if key in ("PK", "FK"):
                d.run(paragraph, key + "  ", size=attr_pt - 2, bold=True,
                      color=d.ACCENT if key == "PK" else d.TEAL)
                d.run(paragraph, attribute.split(None, 1)[1] if len(attribute.split()) > 1
                      else "", size=attr_pt, color=d.INK, bold=key == "PK")
            else:
                d.run(paragraph, attribute, size=attr_pt, color=d.INK)
    return boxes


def _bus(slide, spec, left, top, width, height, colours):
    n = len(spec.nodes)
    bus_y = top + height / 2
    d.arrow(slide, left + Inches(0.2), bus_y, left + width - Inches(0.2), bus_y,
            color=d.NAVY, weight=4, head=False)
    slot = (width - Inches(0.4)) / n
    w = min(MAX_NODE_W, slot * 0.82)
    h = min(MAX_NODE_H, height / 2 - Inches(0.6))
    placed = {}
    for k, node in enumerate(spec.nodes):
        cx = left + Inches(0.2) + slot * (k + 0.5)
        above = k % 2 == 0
        cy = bus_y - Inches(0.55) - h / 2 if above else bus_y + Inches(0.55) + h / 2
        placed[node.id] = (cx, cy, w, h)
        d.arrow(slide, cx, cy + (h / 2 if above else -h / 2), cx, bus_y,
                color=d.NAVY, weight=2, head=False)
    trimmed = spec.model_copy(update={"edges": []})
    return _draw_graph(slide, trimmed, placed, colours)


# ---- entry point --------------------------------------------------------------------

def _shrink(node) -> float:
    if node.shape == "decision":
        return 0.62
    if node.shape in ("cloud", "data", "actor", "database", "document"):
        return 0.78
    return 0.9


def _words_fit(spec: DiagramSpec, placed: dict[str, tuple]) -> bool:
    """Whether every label's longest word fits its node on one line at the minimum size.

    When it does not, the renderer breaks the word in the middle ("Replicati / on").
    Labels are bold, which runs about 10% wider than the regular width estimate.
    """
    for node in spec.nodes:
        width = placed[node.id][2] * _shrink(node) / 12700
        longest = max((len(word) for word in node.label.split()), default=1)
        if longest * LABEL_MIN * d.CHAR_W[d.FONT] * 1.1 > width:
            return False
    return True


def _readable_layered(spec: DiagramSpec, left, top, width, height) -> dict[str, tuple]:
    """A layered layout whose labels fit, turning the flow if it must.

    Five steps left to right in a half-slide frame leave each node about an inch
    wide, too narrow for "Acknowledgment" or "Consistency" at the minimum label
    size. Running the same flow top to bottom gives every node the full width.
    """
    placed = layered(spec, left, top, width, height)
    if _words_fit(spec, placed):
        return placed
    for direction in ("TB", "LR"):
        other = layered(spec, left, top, width, height, direction=direction)
        if _words_fit(spec, other):
            return other
    return placed


def draw_diagram(slide, spec: DiagramSpec, left, top, width, height) -> dict[str, Box]:
    """Lay out and draw `spec` inside the given frame. Returns the node boxes."""
    groups = _groups(spec)
    colours = {n.id: groups[n.group or ""] for n in spec.nodes}
    kind = spec.kind

    if kind == "timeline":
        return _timeline(slide, spec, left, top, width, height, colours)
    if kind == "layered":
        return _bands(slide, spec, left, top, width, height, colours)
    if kind == "sequence":
        return _lanes(slide, spec, left, top, width, height, colours)
    if kind == "er":
        return _er(slide, spec, left, top, width, height, colours)
    if kind == "network" and spec.topology == "bus":
        return _bus(slide, spec, left, top, width, height, colours)

    if kind == "cycle" or (kind == "network" and spec.topology in ("ring", "mesh")):
        placed = ring(spec, left, top, width, height)
    elif kind == "mindmap" or (kind == "network" and spec.topology == "star"):
        placed, centre = radial(spec, left, top, width, height)
        # The hub of a mind map is the topic; it gets the brand colour.
        colours[centre] = (d.NAVY, d.NAVY, d.PAPER)
    elif kind == "tree":
        placed = layered(spec, left, top, width, height, direction="TB")
    elif kind in ("flowchart", "process", "block"):
        placed = _readable_layered(spec, left, top, width, height)
    else:  # architecture, concept_map, network tree/unspecified
        placed = _readable_layered(spec, left, top, width, height)
    return _draw_graph(slide, spec, placed, colours, frame=(top, top + height))
