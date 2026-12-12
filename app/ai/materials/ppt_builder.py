"""Rendering a validated slide plan into a .pptx a teacher can project.

The renderer follows the plan; it never improvises a layout. Each of the plan's
eighteen layouts has one drawing function here, all sharing the chrome and tokens in
`app.ai.materials.design`, so a deck is consistent by construction: the same eyebrow,
heading, takeaway bar and footer on every slide, content placed on the same 12-column
grid, the same five colours used for the same meanings.

What each slide may carry, and how it is drawn:

- diagrams    native, editable shapes via `app.ai.materials.diagrams`
- images      retrieved openly licensed files, contain-fitted (never stretched),
              with author and licence under them and on a closing credits slide
- charts      native PowerPoint charts, with axis titles; values the model marked
              illustrative are labelled so on the slide
- tables      native tables in the deck's colours
- code        Consolas with Pygments highlighting, line numbers, the lines the notes
              refer to highlighted, and the expected output beside it

Speaker notes carry the teaching explanation; the slide carries only what the back
row needs. Nothing here calls a model.

Decks in the previous format (`DeckSpec`, bullets plus a drawing instruction) are
upgraded to the current plan and drawn by the same code, so there is one renderer,
not two.
"""
import re
from pathlib import Path

from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION, XL_TICK_LABEL_POSITION
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt
from pygments import lex
from pygments.lexers import TextLexer, get_lexer_by_name
from pygments.token import Comment, Keyword, Name, Number, Operator, String

from app.ai.materials import design as d
from app.ai.materials.diagrams import draw_diagram
from app.schemas.class_material import DeckSpec
from app.schemas.deck import AgendaItem, DeckPlan, PlanSlide

# The small line above each heading: where in the lecture this slide sits.
EYEBROWS = {
    "roadmap": "Today", "recap": "Last class", "objectives": "By the end of this class",
    "concept": "Key idea", "image_focus": "Look closely",
    "diagram_focus": "How it fits together", "process": "Step by step",
    "comparison": "Side by side", "worked_example": "Worked example",
    "code": "In code", "data": "By the numbers", "table": "At a glance",
    "case_study": "Case study", "question": "Over to you",
    "misconception": "Common misconception", "summary": "Takeaways",
    "closing": "Before next class",
}
# Colour by purpose, always alongside the eyebrow text, never instead of it.
TONES = {
    "roadmap": d.NAVY, "recap": d.NAVY, "objectives": d.NAVY, "summary": d.NAVY,
    "closing": d.TEAL, "worked_example": d.TEAL, "code": d.TEAL, "case_study": d.TEAL,
    "question": d.AMBER, "misconception": d.AMBER,
}
SOFT = {d.NAVY: d.SURFACE, d.TEAL: d.TEAL_SOFT, d.AMBER: d.AMBER_SOFT,
        d.ACCENT: d.ACCENT_SOFT}
MESSAGE_H = Inches(0.78)


class Context:
    def __init__(self, footer: str, total: int, assets: dict, asset_root: Path | None):
        self.footer = footer
        self.total = total
        self.assets = assets
        self.asset_root = asset_root
        self.number = 0


# ---- chrome ---------------------------------------------------------------------

def _blank(prs, background=d.PAPER):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = background
    return slide


def _chrome(prs, s: PlanSlide, ctx: Context):
    """Eyebrow, heading, minutes, footer. Returns (slide, accent colour)."""
    slide = _blank(prs)
    ctx.number += 1
    tone = TONES.get(s.layout, d.ACCENT)

    eyebrow = EYEBROWS.get(s.layout, "")
    if s.topic and s.layout not in ("roadmap", "objectives", "summary", "closing"):
        eyebrow = f"Topic {s.topic}  ·  {eyebrow}"
    d.rect(slide, d.MARGIN, d.EYEBROW_TOP + Inches(0.07), Inches(0.09), Inches(0.2),
           fill=tone)
    _, frame = d.textbox(slide, d.MARGIN + Inches(0.2), d.EYEBROW_TOP, Inches(8),
                         Inches(0.34), anchor=MSO_ANCHOR.MIDDLE)
    d.write(frame, eyebrow.upper(), size=d.CAPTION_PT, bold=True, color=tone)

    if s.minutes:
        text = f"{s.minutes} min"
        width = int(len(text) * 13 * d.CHAR_W[d.FONT] * 12700 * 1.05 + Inches(0.32))
        d.pill(slide, d.SLIDE_W - d.MARGIN - width, d.EYEBROW_TOP - Inches(0.01), text,
               fill=d.SURFACE, color=d.SLATE, size=13)

    size = d.fit_size([s.heading], d.CONTENT_W, d.HEADING_H, d.HEADING_PT, 26,
                      spacing_ratio=0)
    _, frame = d.textbox(slide, d.MARGIN, d.HEADING_TOP, d.CONTENT_W, d.HEADING_H,
                         anchor=MSO_ANCHOR.MIDDLE)
    d.write(frame, s.heading, size=size, bold=True, color=d.NAVY)

    _, frame = d.textbox(slide, d.MARGIN, d.FOOTER_TOP, Inches(9), Inches(0.3),
                         anchor=MSO_ANCHOR.MIDDLE)
    d.write(frame, ctx.footer, size=d.FOOTER_PT, color=d.MUTED)
    _, frame = d.textbox(slide, d.SLIDE_W - d.MARGIN - Inches(1.2), d.FOOTER_TOP,
                         Inches(1.2), Inches(0.3), anchor=MSO_ANCHOR.MIDDLE)
    d.write(frame, f"{ctx.number} / {ctx.total}", size=d.FOOTER_PT, color=d.MUTED,
            align=PP_ALIGN.RIGHT)
    if s.speaker_notes:
        slide.notes_slide.notes_text_frame.text = s.speaker_notes
    return slide, tone


def _message(slide, text, tone, top=None):
    """The takeaway bar: the one sentence that must survive the slide."""
    top = top if top is not None else d.BODY_BOTTOM - MESSAGE_H
    d.rect(slide, d.MARGIN, top, d.CONTENT_W, MESSAGE_H, fill=SOFT.get(tone, d.SURFACE),
           shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.12)
    d.rect(slide, d.MARGIN, top, Inches(0.1), MESSAGE_H, fill=tone)
    size = d.fit_size([text], d.CONTENT_W - Inches(0.7), MESSAGE_H - Inches(0.1), 22, 16,
                      spacing_ratio=0)
    _, frame = d.textbox(slide, d.MARGIN + Inches(0.35), top, d.CONTENT_W - Inches(0.6),
                         MESSAGE_H, anchor=MSO_ANCHOR.MIDDLE)
    d.write(frame, text, size=size, bold=True, color=d.INK)


def _body(has_message: bool) -> tuple[int, int]:
    """(top, height) of the body area, leaving room for the takeaway bar if any."""
    height = d.BODY_H - (MESSAGE_H + Inches(0.25) if has_message else 0)
    return d.BODY_TOP, int(height)


def _fitting_items(slide, items: list[str], width: int, height: int, min_pt: float):
    """The points that fit the box at the smallest readable size; the rest go to notes.

    A list that does not fit even at the minimum size used to be drawn anyway and
    ran under the takeaway bar, cutting a point off mid-sentence. The points that
    fit stay on the slide, and the rest are added to the speaker notes, so nothing
    the teacher needs is lost.
    """
    usable = height / 12700
    kept = list(items)
    while len(kept) > 1 and d.text_height(kept, min_pt, width,
                                          spacing_pt=min_pt * 0.6) > usable:
        kept.pop()
    dropped = items[len(kept):]
    if dropped:
        notes = slide.notes_slide.notes_text_frame
        extra = "Also make these points (no room on the slide):\n" + "\n".join(
            f"- {item}" for item in dropped)
        notes.text = f"{notes.text}\n\n{extra}" if notes.text else extra
    return kept


def _bullets(slide, items, left, top, width, height, *, tone=d.ACCENT, max_pt=24,
             min_pt=d.MIN_READ_PT, marker="dot", color=d.INK):
    """A list with real markers: dots, numbers or checks. Returns the size used."""
    if not items:
        return max_pt
    indent_ratio = 1.6
    items = _fitting_items(slide, list(items), int(width - Pt(min_pt * indent_ratio)),
                           int(height), min_pt)
    size = d.fit_size(list(items), int(width - Pt(max_pt * indent_ratio)), int(height),
                      max_pt, min_pt, spacing_ratio=0.6)
    _, frame = d.textbox(slide, left, top, width, height)
    mark_colour = d.TEAL if marker == "check" else tone
    for k, item in enumerate(items):
        paragraph = d.write(frame, item, size=size, color=color, first=k == 0,
                            space_after=size * 0.6)
        d.bullet(paragraph, marker, mark_colour, size,
                 indent_emu=int(Pt(size * indent_ratio)))
    return size


def _panel(slide, left, top, width, height, *, title=None, tone=d.ACCENT, fill=None,
           text=None, text_pt=20, title_pt=15, bold=False):
    shape = d.rect(slide, left, top, width, height, fill=fill or SOFT.get(tone, d.SURFACE),
                   shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.06)
    shape.text_frame.text = ""
    y = top + Inches(0.18)
    if title:
        _, frame = d.textbox(slide, left + Inches(0.25), y, width - Inches(0.5),
                             Inches(0.34))
        d.write(frame, title.upper(), size=title_pt, bold=True, color=tone)
        y += Inches(0.45)
    if text:
        avail = top + height - y - Inches(0.15)
        size = d.fit_size([text], int(width - Inches(0.5)), int(avail), text_pt, 16,
                          spacing_ratio=0)
        _, frame = d.textbox(slide, left + Inches(0.25), y, width - Inches(0.5), avail)
        d.write(frame, text, size=size, color=d.INK, bold=bold)
    return y


# ---- visual blocks -----------------------------------------------------------------

def _image(slide, s: PlanSlide, ctx: Context, left, top, width, height) -> bool:
    asset = ctx.assets.get(s.id)
    if not asset or ctx.asset_root is None:
        return False
    path = Path(ctx.asset_root) / asset["file"]
    if not path.exists():
        return False
    caption_h = Inches(0.32)
    box_h = height - caption_h
    ratio = asset["width"] / max(1, asset["height"])
    # Contain, never stretch: the image keeps its proportions inside the frame.
    w, h = width, width / ratio
    if h > box_h:
        h, w = box_h, box_h * ratio
    x, y = left + (width - w) / 2, top + (box_h - h) / 2
    picture = slide.shapes.add_picture(str(path), int(x), int(y), int(w), int(h))
    picture.line.color.rgb = d.LINE
    picture.line.width = Pt(0.75)
    credit = f"Image: {asset['author']} · {asset['licence']} · {asset['provider']}"
    _, frame = d.textbox(slide, left, top + box_h + Inches(0.04), width, caption_h)
    d.write(frame, credit[:150], size=11, color=d.MUTED,
            align=PP_ALIGN.CENTER)
    return True


def _chart(slide, chart_spec, left, top, width, height):
    kinds = {"column": XL_CHART_TYPE.COLUMN_CLUSTERED, "bar": XL_CHART_TYPE.BAR_CLUSTERED,
             "line": XL_CHART_TYPE.LINE_MARKERS, "pie": XL_CHART_TYPE.PIE}
    data = CategoryChartData()
    data.categories = chart_spec.categories
    for series in chart_spec.series:
        data.add_series(series.name, series.values)
    frame = slide.shapes.add_chart(kinds[chart_spec.kind], int(left), int(top),
                                   int(width), int(height), data)
    chart = frame.chart
    chart.font.size = Pt(15)
    chart.font.name = d.FONT
    chart.font.color.rgb = d.INK
    chart.has_title = True
    chart.chart_title.text_frame.text = chart_spec.title
    title_run = chart.chart_title.text_frame.paragraphs[0].runs[0]
    title_run.font.size = Pt(18)
    title_run.font.bold = True
    title_run.font.color.rgb = d.NAVY
    palette = [d.ACCENT, d.TEAL, d.AMBER]
    if chart_spec.kind == "pie":
        chart.has_legend = True
        chart.legend.position = XL_LEGEND_POSITION.RIGHT
        chart.legend.include_in_layout = False
        points = chart.plots[0].series[0].points
        fills = [g[1] for g in d.GROUP_PALETTE]
        for i in range(len(chart_spec.categories)):
            points[i].format.fill.solid()
            points[i].format.fill.fore_color.rgb = fills[i % len(fills)]
        chart.plots[0].has_data_labels = True
        chart.plots[0].data_labels.font.size = Pt(14)
        return
    chart.has_legend = len(chart_spec.series) > 1
    if chart.has_legend:
        chart.legend.position = XL_LEGEND_POSITION.BOTTOM
        chart.legend.include_in_layout = False
    for i, series in enumerate(chart.plots[0].series):
        colour = palette[i % len(palette)]
        if chart_spec.kind == "line":
            series.format.line.color.rgb = colour
            series.format.line.width = Pt(3)
            series.smooth = False
        else:
            series.format.fill.solid()
            series.format.fill.fore_color.rgb = colour
    for axis, label in ((chart.category_axis, chart_spec.x_label),
                        (chart.value_axis, chart_spec.y_label)):
        axis.has_title = bool(label)
        if label:
            axis.axis_title.text_frame.text = label
            r = axis.axis_title.text_frame.paragraphs[0].runs[0]
            r.font.size = Pt(14)
            r.font.color.rgb = d.SLATE
        axis.tick_labels.font.size = Pt(14)
        axis.format.line.color.rgb = d.LINE
    chart.value_axis.has_major_gridlines = True
    chart.value_axis.major_gridlines.format.line.color.rgb = d.LINE
    chart.category_axis.tick_label_position = XL_TICK_LABEL_POSITION.LOW


def _table(slide, spec, left, top, width, height):
    rows, cols = len(spec.rows) + 1, len(spec.columns)
    all_text = list(spec.columns) + [c for row in spec.rows for c in row]
    longest = max(len(t) for t in all_text)
    size = 20 if longest <= 24 and rows <= 5 else (18 if longest <= 40 else 16)
    row_h = Pt(size * d.LINE_HEIGHT * 2 + 14)
    height = min(height, int(row_h * rows + Inches(0.1)))
    shape = slide.shapes.add_table(rows, cols, int(left), int(top), int(width),
                                   int(height))
    table = shape.table
    # Wider columns for the longer content, within reason.
    weights = []
    for c in range(cols):
        cells = [spec.columns[c]] + [row[c] for row in spec.rows]
        weights.append(max(8, min(40, max(len(t) for t in cells))))
    total = sum(weights)
    for c in range(cols):
        table.columns[c].width = int(width * weights[c] / total)
    for r in range(rows):
        for c in range(cols):
            cell = table.cell(r, c)
            text = spec.columns[c] if r == 0 else spec.rows[r - 1][c]
            cell.fill.solid()
            cell.fill.fore_color.rgb = (d.NAVY if r == 0 else
                                        (d.SURFACE if r % 2 == 0 else d.PAPER))
            cell.margin_left = cell.margin_right = Inches(0.12)
            cell.margin_top = cell.margin_bottom = Inches(0.06)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            frame = cell.text_frame
            frame.word_wrap = True
            frame.text = ""
            d.write(frame, text, size=size, bold=r == 0 or c == 0,
                    color=d.PAPER if r == 0 else d.INK)
    return height


TOKEN_COLOURS = [
    (Comment, d.rgb("8B98A9")), (String, d.rgb("A5D6A7")), (Number, d.rgb("F2B880")),
    (Keyword, d.rgb("8CB4FF")), (Name.Function, d.rgb("FFD580")),
    (Name.Builtin, d.rgb("79C0FF")), (Operator, d.rgb("E6EDF3")),
]


def _token_colour(token_type):
    for kind, colour in TOKEN_COLOURS:
        if token_type in kind:
            return colour
    return d.CODE_INK


def _code(slide, code, left, top, width, height):
    """A dark code panel with line numbers and the noted lines highlighted."""
    lines = code.source.rstrip("\n").split("\n")
    longest = max(len(line) for line in lines) + 4
    inset = Inches(0.25)
    size = min(24, (height - 2 * inset) / 12700 / (len(lines) * 1.25),
               (width - 2 * inset) / 12700 / (longest * d.CHAR_W[d.MONO]))
    size = max(12, int(size))
    line_h = Pt(size * 1.25)
    panel_h = min(height, int(line_h * len(lines) + 2 * inset))
    panel = d.rect(slide, left, top, width, panel_h, fill=d.CODE_BG,
                   shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.04)
    panel.text_frame.text = ""
    noted = {note.line for note in code.notes}
    for number in sorted(noted):
        d.rect(slide, left + Inches(0.08), top + inset + line_h * (number - 1),
               width - Inches(0.16), line_h, fill=d.rgb("23324D"))
    try:
        lexer = get_lexer_by_name(code.language.lower())
    except Exception:  # unknown language: plain text, still monospaced
        lexer = TextLexer()
    _, frame = d.textbox(slide, left + inset, top + inset, width - 2 * inset,
                         panel_h - 2 * inset, wrap=False)
    for index, line in enumerate(lines):
        paragraph = frame.paragraphs[0] if index == 0 else frame.add_paragraph()
        paragraph.line_spacing = line_h
        paragraph.space_after = 0
        d.run(paragraph, f"{index + 1:>2}  ", size=size, font=d.MONO,
              color=d.rgb("FFD580") if index + 1 in noted else d.rgb("5C6B80"))
        for token_type, value in lex(line, lexer):
            value = value.rstrip("\n")
            if value:
                d.run(paragraph, value, size=size, font=d.MONO,
                      color=_token_colour(token_type),
                      italic=token_type in Comment)
    return panel_h


# ---- layouts ----------------------------------------------------------------------

def _title(prs, plan: DeckPlan, s: PlanSlide | None, ctx: Context, class_label: str):
    slide = _blank(prs, background=d.NAVY)
    d.rect(slide, 0, 0, Inches(0.28), d.SLIDE_H, fill=d.ACCENT)
    top = Inches(1.7)
    if class_label:
        d.pill(slide, Inches(1.1), top, class_label.upper(), fill=d.rgb("1D4E89"),
               color=d.PAPER, size=14)
        top += Inches(0.75)
    size = d.fit_size([plan.title], Inches(10.6), Inches(2.2), 48, 34, spacing_ratio=0)
    _, frame = d.textbox(slide, Inches(1.1), top, Inches(10.6), Inches(2.3),
                         anchor=MSO_ANCHOR.TOP)
    d.write(frame, plan.title, size=size, bold=True, color=d.PAPER)
    title_h = d.text_height([plan.title], size, Inches(10.6))
    top += Pt(title_h) + Inches(0.3)
    subtitle = plan.subtitle or (s.message if s else None)
    # A subtitle that only repeats the title is noise on the first thing the class sees.
    if subtitle and subtitle.strip().casefold() != plan.title.strip().casefold():
        _, frame = d.textbox(slide, Inches(1.1), top, Inches(10.6), Inches(1.0))
        d.write(frame, subtitle, size=22, color=d.rgb("C7D5E8"))
    d.hline(slide, Inches(1.1), Inches(6.35), Inches(1.4), color=d.ACCENT, weight=3)
    _, frame = d.textbox(slide, Inches(1.1), Inches(6.5), Inches(10), Inches(0.4))
    d.write(frame, ctx.footer, size=15, color=d.rgb("C7D5E8"))
    if s and s.speaker_notes:
        slide.notes_slide.notes_text_frame.text = s.speaker_notes


def _roadmap(prs, s, ctx):
    slide, tone = _chrome(prs, s, ctx)
    items = s.agenda
    n = len(items)
    # Equal cards carry the labels, where a narrow card would break a word; the time
    # bar beneath carries the proportions, where they can be compared at a glance.
    gap = Inches(0.22)
    card_w = (d.CONTENT_W - gap * (n - 1)) / n
    card_h = Inches(2.35)
    top = d.BODY_TOP + Inches(0.15)
    label_pt = min(d.fit_size([i.label], int(card_w - Inches(0.5)), Inches(1.15), 26, 16,
                              spacing_ratio=0) for i in items)
    colours = [d.GROUP_PALETTE[k % len(d.GROUP_PALETTE)] for k in range(n)]
    for k, item in enumerate(items):
        x = d.MARGIN + k * (card_w + gap)
        fill, border, text = colours[k]
        card = d.rect(slide, x, top, card_w, card_h, fill=fill,
                      shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.06)
        card.text_frame.text = ""
        _, frame = d.textbox(slide, x + Inches(0.25), top + Inches(0.22),
                             card_w - Inches(0.5), Inches(0.6))
        d.write(frame, f"{k + 1:02d}", size=30, bold=True, color=border)
        _, frame = d.textbox(slide, x + Inches(0.25), top + Inches(0.85),
                             card_w - Inches(0.5), Inches(1.2))
        d.write(frame, item.label, size=label_pt, bold=True, color=text)
        _, frame = d.textbox(slide, x + Inches(0.25), top + card_h - Inches(0.5),
                             card_w - Inches(0.5), Inches(0.35))
        d.write(frame, f"{item.minutes} min", size=16, bold=True, color=border)

    bar_top = top + card_h + Inches(0.55)
    bar_h = Inches(0.42)
    total = sum(i.minutes for i in items) or 1
    x, elapsed = d.MARGIN, 0
    _, frame = d.textbox(slide, d.MARGIN, bar_top - Inches(0.4), Inches(4), Inches(0.32))
    d.write(frame, "WHERE THE HOUR GOES", size=13, bold=True, color=d.SLATE)
    for k, item in enumerate(items):
        w = d.CONTENT_W * item.minutes / total
        d.rect(slide, x, bar_top, w - Inches(0.03), bar_h, fill=colours[k][1])
        # The clock under the bar: where the teacher should be by then.
        _, frame = d.textbox(slide, x - Inches(0.3), bar_top + bar_h + Inches(0.06),
                             Inches(0.6), Inches(0.3))
        d.write(frame, f"{elapsed}'", size=14, color=d.SLATE, align=PP_ALIGN.CENTER)
        elapsed += item.minutes
        x += w
    _, frame = d.textbox(slide, d.MARGIN + d.CONTENT_W - Inches(0.3),
                         bar_top + bar_h + Inches(0.06), Inches(0.6), Inches(0.3))
    d.write(frame, f"{elapsed}'", size=14, color=d.SLATE, align=PP_ALIGN.CENTER)
    if s.message:
        _message(slide, s.message, tone)


def _recap(prs, s, ctx):
    slide, tone = _chrome(prs, s, ctx)
    top, height = _body(False)
    if s.message:
        _bullets(slide, s.points, d.col_x(0), top + Inches(0.2), d.span_w(7),
                 height - Inches(0.2), marker="check", tone=tone)
        _panel(slide, d.col_x(7), top + Inches(0.2), d.span_w(5), height - Inches(0.6),
               title="Today", tone=d.ACCENT, text=s.message, text_pt=26, bold=True)
    else:
        _bullets(slide, s.points, d.col_x(0), top + Inches(0.2), d.CONTENT_W,
                 height - Inches(0.2), marker="check", tone=tone)


def _objectives(prs, s, ctx):
    slide, tone = _chrome(prs, s, ctx)
    items = s.points[:4]
    top = d.BODY_TOP + Inches(0.15)
    cols = 2 if len(items) == 4 else len(items)
    rows = 2 if len(items) == 4 else 1
    gap = Inches(0.3)
    card_w = (d.CONTENT_W - gap * (cols - 1)) / cols
    card_h = (d.BODY_H - Inches(0.3) - gap * (rows - 1)) / rows
    size = min(d.fit_size([t], int(card_w - Inches(1.4)), int(card_h - Inches(0.4)), 26,
                          17, spacing_ratio=0) for t in items)
    # Cards as tall as the longest objective needs, and the block centred, so a
    # three-objective slide is not three tall boxes over an empty band.
    needed = max(Pt(d.text_height([t], size, int(card_w - Inches(1.4)))) for t in items)
    card_h = min(card_h, max(Inches(1.6), int(needed + Inches(0.6))))
    block_h = card_h * rows + gap * (rows - 1)
    top = d.BODY_TOP + (d.BODY_H - block_h) / 2
    for k, text in enumerate(items):
        r, c = divmod(k, cols)
        x = d.MARGIN + c * (card_w + gap)
        y = top + r * (card_h + gap)
        card = d.rect(slide, x, y, card_w, card_h, fill=d.SURFACE,
                      shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.06)
        card.text_frame.text = ""
        circle = d.rect(slide, x + Inches(0.3), y + Inches(0.3), Inches(0.62),
                        Inches(0.62), fill=d.ACCENT, shape=MSO_SHAPE.OVAL)
        d.label_shape(circle, str(k + 1), size=20, color=d.PAPER, bold=True, inset=0)
        verb, _, rest = text.partition(" ")
        _, frame = d.textbox(slide, x + Inches(1.15), y + Inches(0.25),
                             card_w - Inches(1.4), card_h - Inches(0.4),
                             anchor=MSO_ANCHOR.TOP)
        paragraph = frame.paragraphs[0]
        d.run(paragraph, verb + " ", size=size, bold=True, color=d.ACCENT)
        d.run(paragraph, rest, size=size, color=d.INK)


def _concept(prs, s, ctx):
    slide, tone = _chrome(prs, s, ctx)
    top, height = _body(bool(s.message))
    has_visual = bool(s.diagram) or (s.image and s.id in ctx.assets)
    if has_visual:
        left_w = d.span_w(5)
        def_h = _definition_height(s.definition, left_w, 24, int(height * 0.6))
        _definition(slide, s.definition, d.col_x(0), top, left_w, def_h)
        if s.points:
            _bullets(slide, s.points, d.col_x(0), top + def_h + Inches(0.25), left_w,
                     height - def_h - Inches(0.25), max_pt=20, tone=tone)
        vx, vw = d.col_x(5) + Inches(0.15), d.span_w(7) - Inches(0.15)
        if s.diagram:
            _framed_diagram(slide, s.diagram, vx, top, vw, height)
        else:
            _image(slide, s, ctx, vx, top, vw, height)
    else:
        def_pt = 28 if s.points else 32
        def_h = (_definition_height(s.definition, d.CONTENT_W, def_pt, Inches(2.0))
                 if s.points else height)
        _definition(slide, s.definition, d.MARGIN, top, d.CONTENT_W, def_h, max_pt=def_pt)
        rest_top = top + def_h + Inches(0.35)
        rest_h = height - def_h - Inches(0.35)
        if len(s.points) > 3:
            # Five narrow cards set the text too small to read; two columns of
            # bullets keep it at body size.
            half = (len(s.points) + 1) // 2
            col_w = (d.CONTENT_W - Inches(0.4)) / 2
            size = d.fit_size(list(s.points), int(col_w - Pt(24 * 1.6)), int(rest_h),
                              24, 17, spacing_ratio=0.6)
            for k, chunk in enumerate((s.points[:half], s.points[half:])):
                _bullets(slide, chunk, d.MARGIN + k * (col_w + Inches(0.4)), rest_top,
                         col_w, rest_h, tone=tone, max_pt=size, min_pt=size)
        elif s.points:
            _cards(slide, s.points, d.MARGIN, rest_top, d.CONTENT_W, rest_h, tone)
    if s.message:
        _message(slide, s.message, tone)


def _definition_height(text, width, max_pt, cap):
    """What a definition panel actually needs: its text at full size plus padding."""
    inner = int(width - Inches(0.75))
    size = d.fit_size([text], inner, int(cap - Inches(0.4)), max_pt, 17, spacing_ratio=0)
    return int(min(cap, Pt(d.text_height([text], size, inner)) + Inches(0.5)))


def _definition(slide, text, left, top, width, height, max_pt=24):
    if not text:
        return
    card = d.rect(slide, left, top, width, height, fill=d.ACCENT_SOFT,
                  shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.05)
    card.text_frame.text = ""
    d.rect(slide, left, top, Inches(0.1), height, fill=d.ACCENT)
    size = d.fit_size([text], int(width - Inches(0.75)), int(height - Inches(0.4)),
                      max_pt, 17, spacing_ratio=0)
    _, frame = d.textbox(slide, left + Inches(0.4), top + Inches(0.1),
                         width - Inches(0.65), height - Inches(0.2),
                         anchor=MSO_ANCHOR.MIDDLE)
    d.write(frame, text, size=size, color=d.INK)


def _cards(slide, items, left, top, width, height, tone):
    """Short points as a row of equal cards, for slides without a visual."""
    n = len(items)
    gap = Inches(0.25)
    w = (width - gap * (n - 1)) / n
    h = min(height, Inches(2.4))
    size = min(d.fit_size([t], int(w - Inches(0.5)), int(h - Inches(0.6)), 22, 16,
                          spacing_ratio=0) for t in items)
    for k, text in enumerate(items):
        x = left + k * (w + gap)
        card = d.rect(slide, x, top, w, h, fill=d.SURFACE,
                      shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.06)
        card.text_frame.text = ""
        d.rect(slide, x + Inches(0.25), top + Inches(0.28), Inches(0.5), Inches(0.07),
               fill=tone)
        _, frame = d.textbox(slide, x + Inches(0.25), top + Inches(0.5),
                             w - Inches(0.5), h - Inches(0.65))
        d.write(frame, text, size=size, color=d.INK)


def _framed_diagram(slide, spec, left, top, width, height):
    caption_h = Inches(0.42) if spec.caption else 0
    inner = Inches(0.15)
    draw_diagram(slide, spec, left + inner, top + inner, width - 2 * inner,
                 height - caption_h - 2 * inner)
    if spec.caption:
        _, frame = d.textbox(slide, left, top + height - caption_h, width, caption_h,
                             anchor=MSO_ANCHOR.MIDDLE)
        size = d.fit_size([spec.caption], int(width), int(caption_h), 16, 14,
                          spacing_ratio=0)
        d.write(frame, spec.caption, size=size, color=d.SLATE, align=PP_ALIGN.CENTER,
                italic=True)


def _diagram_focus(prs, s, ctx):
    slide, tone = _chrome(prs, s, ctx)
    top, height = _body(bool(s.message))
    if s.points:
        _framed_diagram(slide, s.diagram, d.col_x(0), top, d.span_w(8), height)
        x = d.col_x(8) + Inches(0.15)
        w = d.span_w(4) - Inches(0.15)
        panel = d.rect(slide, x, top, w, height, fill=d.SURFACE,
                       shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.05)
        panel.text_frame.text = ""
        _, frame = d.textbox(slide, x + Inches(0.2), top + Inches(0.18), w - Inches(0.4),
                             Inches(0.35))
        d.write(frame, "NOTICE", size=14, bold=True, color=tone)
        _bullets(slide, s.points, x + Inches(0.15), top + Inches(0.65), w - Inches(0.3),
                 height - Inches(0.8), max_pt=22, min_pt=16, marker="number", tone=tone)
    else:
        _framed_diagram(slide, s.diagram, d.MARGIN, top, d.CONTENT_W, height)
    if s.message:
        _message(slide, s.message, tone)


def _image_focus(prs, s, ctx):
    slide, tone = _chrome(prs, s, ctx)
    top, height = _body(bool(s.message))
    placed = _image(slide, s, ctx, d.col_x(0), top, d.span_w(7), height)
    if placed:
        _bullets(slide, s.points, d.col_x(7) + Inches(0.2), top + Inches(0.1),
                 d.span_w(5) - Inches(0.2), height - Inches(0.1), marker="number",
                 tone=tone, max_pt=22)
    else:
        # The image could not be found under an open licence. The annotations still
        # teach; the speaker notes say what to show instead.
        _bullets(slide, s.points, d.MARGIN, top + Inches(0.1), d.CONTENT_W,
                 height - Inches(0.1), marker="number", tone=tone)
    if s.message:
        _message(slide, s.message, tone)


def _process(prs, s, ctx):
    slide, tone = _chrome(prs, s, ctx)
    top, height = _body(bool(s.message))
    steps = s.steps
    n = len(steps)
    gap = Inches(0.45)
    w = (d.CONTENT_W - gap * (n - 1)) / n
    inner = int(w - Inches(0.4))
    title_pt = min(d.fit_size([st.title], inner, Inches(0.95), 24, 16, spacing_ratio=0)
                   for st in steps)
    details = [st.detail for st in steps if st.detail]
    max_detail_h = height - Inches(2.2)
    detail_pt = min([d.fit_size([t], inner, int(max_detail_h), 22, 15, spacing_ratio=0)
                     for t in details] or [22])
    # The card is as tall as its content needs, and the row is centred: a fixed
    # height left the lower half of every card empty.
    title_h = max(Pt(d.text_height([st.title], title_pt, inner)) for st in steps)
    detail_h = max([Pt(d.text_height([t], detail_pt, inner)) for t in details] or [0])
    h = min(height, int(Inches(1.0) + title_h + Inches(0.2) + detail_h + Inches(0.35)))
    y = top + (height - h) / 2
    for k, step in enumerate(steps):
        x = d.MARGIN + k * (w + gap)
        fill, border, text = d.GROUP_PALETTE[0]
        card = d.rect(slide, x, y, w, h, fill=d.SURFACE,
                      shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.06)
        card.text_frame.text = ""
        circle = d.rect(slide, x + Inches(0.2), y + Inches(0.22), Inches(0.6),
                        Inches(0.6), fill=d.ACCENT, shape=MSO_SHAPE.OVAL)
        d.label_shape(circle, str(k + 1), size=20, bold=True, color=d.PAPER, inset=0)
        _, frame = d.textbox(slide, x + Inches(0.2), y + Inches(1.0), w - Inches(0.4),
                             Inches(1.0))
        d.write(frame, step.title, size=title_pt, bold=True, color=d.NAVY)
        if step.detail:
            _, frame = d.textbox(slide, x + Inches(0.2), y + Inches(1.0) +
                                 Pt(d.text_height([step.title], title_pt,
                                                  int(w - Inches(0.4)))) + Inches(0.15),
                                 w - Inches(0.4), h - Inches(2.0))
            d.write(frame, step.detail, size=detail_pt, color=d.INK)
        if k < n - 1:
            ax = x + w + Inches(0.06)
            d.arrow(slide, ax, y + h / 2, ax + gap - Inches(0.12), y + h / 2,
                    color=d.ACCENT, weight=2.5)
    if s.message:
        _message(slide, s.message, tone)


def _comparison(prs, s, ctx):
    slide, tone = _chrome(prs, s, ctx)
    top, height = _body(bool(s.message))
    c = s.comparison
    aspect_w, side_w = d.span_w(3), (d.CONTENT_W - d.span_w(3) - Inches(0.3)) / 2
    x_left = d.MARGIN + aspect_w + Inches(0.15)
    x_right = x_left + side_w + Inches(0.15)
    head_h = Inches(0.62)
    for x, title, colour in ((x_left, c.left_title, d.ACCENT),
                             (x_right, c.right_title, d.TEAL)):
        head = d.rect(slide, x, top, side_w, head_h, fill=colour,
                      shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.15)
        d.label_shape(head, title, size=22, bold=True, color=d.PAPER)
    rows = c.rows
    avail = height - head_h - Inches(0.15)
    row_h = min(Inches(1.25), avail / len(rows))
    cells = [r.left for r in rows] + [r.right for r in rows]
    size = min(d.fit_size([t], int(side_w - Inches(0.4)), int(row_h - Inches(0.12)), 22,
                          16, spacing_ratio=0) for t in cells)
    y = top + head_h + Inches(0.12)
    for k, row in enumerate(rows):
        if k % 2 == 0:
            band = d.rect(slide, d.MARGIN, y, d.CONTENT_W, row_h, fill=d.SURFACE,
                          shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.08)
            band.text_frame.text = ""
        for x, w, text, bold, colour in (
                (d.MARGIN + Inches(0.2), aspect_w - Inches(0.2), row.aspect, True, d.NAVY),
                (x_left + Inches(0.2), side_w - Inches(0.3), row.left, False, d.INK),
                (x_right + Inches(0.2), side_w - Inches(0.3), row.right, False, d.INK)):
            _, frame = d.textbox(slide, x, y, w, row_h, anchor=MSO_ANCHOR.MIDDLE)
            d.write(frame, text, size=size, bold=bold, color=colour)
        y += row_h
    if s.message:
        _message(slide, s.message, tone)


def _steps_list(slide, steps, left, top, width, height, tone):
    """Steps as one natively numbered list: the bold step, then its detail."""
    texts = [f"{st.title}" + (f" — {st.detail}" if st.detail else "") for st in steps]
    size = d.fit_size(texts, int(width - Pt(24 * 1.6)), int(height), 22, 16,
                      spacing_ratio=0.7)
    _, frame = d.textbox(slide, left, top, width, height)
    for k, step in enumerate(steps):
        paragraph = frame.paragraphs[0] if k == 0 else frame.add_paragraph()
        paragraph.space_after = Pt(size * 0.7)
        d.run(paragraph, step.title, size=size, bold=True, color=d.NAVY)
        if step.detail:
            d.run(paragraph, " — " + step.detail, size=size, color=d.INK)
        d.bullet(paragraph, "number", tone, size, indent_emu=int(Pt(size * 1.6)))


def _worked_example(prs, s, ctx):
    slide, tone = _chrome(prs, s, ctx)
    top, height = _body(False)
    left_w = d.span_w(5)
    right_x, right_w = d.col_x(5) + Inches(0.2), d.span_w(7) - Inches(0.2)
    gap = Inches(0.25)
    if s.code:
        # Left: the problem, then how to solve it. Right: the code, and directly under
        # it what it produces. Panels are as tall as their text, not a fixed share.
        problem_h = _panel_height(s.problem, left_w, 22, max_h=height * 0.45)
        _panel(slide, d.col_x(0), top, left_w, problem_h, title="Problem", tone=d.NAVY,
               fill=d.SURFACE, text=s.problem, text_pt=22)
        _steps_list(slide, s.steps, d.col_x(0), top + problem_h + Inches(0.3), left_w,
                    height - problem_h - Inches(0.3), tone)
        result_h = _panel_height(s.result, right_w, 22, max_h=Inches(1.6))
        code_h = _code(slide, s.code, right_x, top, right_w, height - result_h - gap)
        _panel(slide, right_x, top + code_h + gap, right_w, result_h, title="Result",
               tone=d.TEAL, text=s.result, text_pt=22, bold=True)
    else:
        result_h = _panel_height(s.result, left_w, 22, max_h=Inches(1.8))
        problem_h = min(height - result_h - gap,
                        _panel_height(s.problem, left_w, 24, max_h=height))
        _panel(slide, d.col_x(0), top, left_w, problem_h, title="Problem", tone=d.NAVY,
               fill=d.SURFACE, text=s.problem, text_pt=24)
        _panel(slide, d.col_x(0), top + problem_h + gap, left_w, result_h,
               title="Result", tone=d.TEAL, text=s.result, text_pt=22, bold=True)
        _steps_list(slide, s.steps, right_x + Inches(0.1), top + Inches(0.1),
                    right_w - Inches(0.1), height - Inches(0.1), tone)


def _panel_height(text, width, text_pt, *, max_h, title=True):
    """The height a titled panel needs for `text` at up to `text_pt`."""
    inner = int(width - Inches(0.5))
    size = d.fit_size([text], inner, int(max_h - Inches(0.8)), text_pt, 15,
                      spacing_ratio=0)
    needed = (Inches(0.63) if title else Inches(0.18)) + Pt(
        d.text_height([text], size, inner)) + Inches(0.3)
    return int(min(max_h, needed))


def _code_layout(prs, s, ctx):
    slide, tone = _chrome(prs, s, ctx)
    top, height = _body(bool(s.message))
    code_w = d.span_w(7)
    _code(slide, s.code, d.col_x(0), top, code_w, height)
    x, w = d.col_x(7) + Inches(0.2), d.span_w(5) - Inches(0.2)
    y = top
    output_h = 0
    if s.code.output:
        lines = s.code.output.rstrip("\n").split("\n")
        output_h = min(height * 0.5, Inches(0.6) + Pt(16 * 1.25) * len(lines))
    notes_h = height - output_h - (Inches(0.25) if output_h else 0)
    notes = s.code.notes
    if notes:
        texts = [n.note for n in notes]
        size = d.fit_size(texts, int(w - Inches(0.9)), int(notes_h), 19, 14,
                          spacing_ratio=0.7)
        for note in notes:
            h = Pt(d.text_height([note.note], size, int(w - Inches(0.9))))
            d.pill(slide, x, y + Inches(0.02), f"L{note.line}", fill=d.rgb("23324D"),
                   color=d.rgb("FFD580"), size=13, height=Inches(0.34))
            _, frame = d.textbox(slide, x + Inches(0.8), y, w - Inches(0.8), h + Pt(4))
            d.write(frame, note.note, size=size, color=d.INK)
            y += max(h, Inches(0.36)) + Pt(size * 0.7)
    elif s.points:
        _bullets(slide, s.points, x, y, w, notes_h, max_pt=20, tone=tone)
    if output_h:
        oy = top + height - output_h
        box = d.rect(slide, x, oy, w, output_h, fill=d.SURFACE, line=d.LINE,
                     shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.06)
        box.text_frame.text = ""
        _, frame = d.textbox(slide, x + Inches(0.2), oy + Inches(0.12), w - Inches(0.4),
                             Inches(0.3))
        d.write(frame, "OUTPUT", size=13, bold=True, color=d.TEAL)
        _, frame = d.textbox(slide, x + Inches(0.2), oy + Inches(0.45), w - Inches(0.4),
                             output_h - Inches(0.5), wrap=False)
        for k, line in enumerate(s.code.output.rstrip("\n").split("\n")):
            paragraph = frame.paragraphs[0] if k == 0 else frame.add_paragraph()
            d.run(paragraph, line, size=15, font=d.MONO, color=d.INK)
    if s.message:
        _message(slide, s.message, tone)


def _data(prs, s, ctx):
    slide, tone = _chrome(prs, s, ctx)
    top, height = _body(bool(s.message))
    chart_w = d.span_w(8) if s.points else d.CONTENT_W
    _chart(slide, s.chart, d.col_x(0), top, chart_w, height)
    if s.chart.source == "illustrative":
        d.pill(slide, d.col_x(0), top + height - Inches(0.38), "Illustrative values",
               fill=d.AMBER_SOFT, color=d.AMBER, size=12, height=Inches(0.32))
    if s.points:
        _bullets(slide, s.points, d.col_x(8) + Inches(0.2), top + Inches(0.3),
                 d.span_w(4) - Inches(0.2), height - Inches(0.3), max_pt=20, tone=tone)
    if s.message:
        _message(slide, s.message, tone)


def _table_layout(prs, s, ctx):
    slide, tone = _chrome(prs, s, ctx)
    top, height = _body(bool(s.message))
    caption_h = Inches(0.4) if s.table.caption else 0
    used = _table(slide, s.table, d.MARGIN, top, d.CONTENT_W, height - caption_h)
    if s.table.caption:
        _, frame = d.textbox(slide, d.MARGIN, top + used + Inches(0.08), d.CONTENT_W,
                             caption_h)
        d.write(frame, s.table.caption, size=15, color=d.SLATE, italic=True)
    if s.message:
        _message(slide, s.message, tone)


def _case_study(prs, s, ctx):
    slide, tone = _chrome(prs, s, ctx)
    top, height = _body(False)
    c = s.case
    gap = Inches(0.25)
    w = (d.CONTENT_W - gap) / 2
    h = (height - gap) / 2
    panels = [("Scenario", c.scenario, d.NAVY), ("Problem", c.problem, d.AMBER),
              ("Analysis", c.analysis, d.ACCENT), ("Solution", c.solution, d.TEAL)]
    texts = [p[1] for p in panels]
    size = min(d.fit_size([t], int(w - Inches(0.5)), int(h - Inches(0.75)), 22, 16,
                          spacing_ratio=0) for t in texts)
    for k, (title, text, colour) in enumerate(panels):
        r, col = divmod(k, 2)
        x = d.MARGIN + col * (w + gap)
        y = top + r * (h + gap)
        _panel(slide, x, y, w, h, title=title, tone=colour, text=text, text_pt=size)


def _question(prs, s, ctx):
    slide, tone = _chrome(prs, s, ctx)
    top, height = _body(False)
    questions = s.questions
    size = d.fit_size(questions, int(d.CONTENT_W - Inches(1.3)), int(height - Inches(0.9)),
                      30, 20, spacing_ratio=0.9)
    y = top + Inches(0.15)
    for k, question in enumerate(questions):
        h = Pt(d.text_height([question], size, int(d.CONTENT_W - Inches(1.3))))
        badge = d.rect(slide, d.MARGIN, y + Pt(size * 0.1), Inches(0.7), Inches(0.7),
                       fill=d.AMBER_SOFT, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.2)
        d.label_shape(badge, f"Q{k + 1}", size=18, bold=True, color=d.AMBER, inset=0)
        _, frame = d.textbox(slide, d.MARGIN + Inches(1.0), y, d.CONTENT_W - Inches(1.1),
                             h + Pt(8))
        d.write(frame, question, size=size, color=d.INK)
        y += max(h, Inches(0.8)) + Pt(size * 0.9)
    d.pill(slide, d.MARGIN, d.BODY_BOTTOM - Inches(0.42),
           "Think  ·  Discuss with a neighbour  ·  Share", fill=d.SURFACE,
           color=d.SLATE, size=14, height=Inches(0.4))


def _misconception(prs, s, ctx):
    slide, tone = _chrome(prs, s, ctx)
    top, height = _body(bool(s.message))
    items = s.misconceptions
    gap = Inches(0.22)
    row_h = min(Inches(1.55), (height - gap * (len(items) - 1)) / len(items))
    side_w = (d.CONTENT_W - Inches(0.8)) / 2
    texts = [m.belief for m in items] + [m.reality for m in items]
    size = min(d.fit_size([t], int(side_w - Inches(1.1)), int(row_h - Inches(0.2)), 21,
                          14, spacing_ratio=0) for t in texts)
    y = top
    for item in items:
        for x, text, fill, colour, mark in (
                (d.MARGIN, item.belief, d.RED_SOFT, d.RED, "✗"),
                (d.MARGIN + side_w + Inches(0.8), item.reality, d.TEAL_SOFT, d.TEAL, "✓")):
            card = d.rect(slide, x, y, side_w, row_h, fill=fill,
                          shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.1)
            card.text_frame.text = ""
            badge = d.rect(slide, x + Inches(0.22), y + row_h / 2 - Inches(0.27),
                           Inches(0.54), Inches(0.54), fill=colour, shape=MSO_SHAPE.OVAL)
            d.label_shape(badge, mark, size=18, bold=True, color=d.PAPER, inset=0)
            _, frame = d.textbox(slide, x + Inches(0.95), y, side_w - Inches(1.15), row_h,
                                 anchor=MSO_ANCHOR.MIDDLE)
            d.write(frame, text, size=size, color=d.INK, bold=colour == d.TEAL)
        d.arrow(slide, d.MARGIN + side_w + Inches(0.15), y + row_h / 2,
                d.MARGIN + side_w + Inches(0.65), y + row_h / 2, color=d.SLATE, weight=2.5)
        y += row_h + gap
    if s.message:
        _message(slide, s.message, tone)


def _summary(prs, s, ctx):
    slide, tone = _chrome(prs, s, ctx)
    top, height = _body(bool(s.message))
    if s.diagram:
        _bullets(slide, s.points, d.col_x(0), top + Inches(0.1), d.span_w(5),
                 height - Inches(0.1), marker="number", tone=d.ACCENT, max_pt=22)
        _framed_diagram(slide, s.diagram, d.col_x(5) + Inches(0.2), top,
                        d.span_w(7) - Inches(0.2), height)
    else:
        items = s.points
        gap = Inches(0.2)
        row_h = min(Inches(1.05), (height - gap * (len(items) - 1)) / len(items))
        size = min(d.fit_size([t], int(d.CONTENT_W - Inches(1.6)), int(row_h - Inches(0.1)),
                              24, 16, spacing_ratio=0) for t in items)
        y = top
        for k, text in enumerate(items):
            band = d.rect(slide, d.MARGIN, y, d.CONTENT_W, row_h, fill=d.SURFACE,
                          shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.12)
            band.text_frame.text = ""
            _, frame = d.textbox(slide, d.MARGIN + Inches(0.3), y, Inches(0.9), row_h,
                                 anchor=MSO_ANCHOR.MIDDLE)
            d.write(frame, f"{k + 1:02d}", size=26, bold=True, color=d.ACCENT)
            _, frame = d.textbox(slide, d.MARGIN + Inches(1.3), y,
                                 d.CONTENT_W - Inches(1.5), row_h, anchor=MSO_ANCHOR.MIDDLE)
            d.write(frame, text, size=size, color=d.INK)
            y += row_h + gap
    if s.message:
        _message(slide, s.message, tone)


def _closing(prs, s, ctx):
    slide, tone = _chrome(prs, s, ctx)
    top, height = _body(False)
    left_w = d.span_w(7) if s.next_up else d.CONTENT_W
    panel = d.rect(slide, d.col_x(0), top, left_w, height, fill=d.TEAL_SOFT,
                   shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.04)
    panel.text_frame.text = ""
    _, frame = d.textbox(slide, d.col_x(0) + Inches(0.35), top + Inches(0.25),
                         left_w - Inches(0.6), Inches(0.4))
    d.write(frame, "PRACTICE", size=15, bold=True, color=d.TEAL)
    _bullets(slide, s.points, d.col_x(0) + Inches(0.35), top + Inches(0.85),
             left_w - Inches(0.7), height - Inches(1.0), marker="check", tone=d.TEAL,
             max_pt=22)
    if s.next_up:
        x, w = d.col_x(7) + Inches(0.2), d.span_w(5) - Inches(0.2)
        card = d.rect(slide, x, top, w, height, fill=d.NAVY,
                      shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.04)
        card.text_frame.text = ""
        _, frame = d.textbox(slide, x + Inches(0.35), top + Inches(0.25), w - Inches(0.6),
                             Inches(0.4))
        d.write(frame, "NEXT CLASS", size=15, bold=True, color=d.rgb("9DB8E6"))
        size = d.fit_size([s.next_up], int(w - Inches(0.7)), int(height - Inches(1.2)),
                          26, 17, spacing_ratio=0)
        _, frame = d.textbox(slide, x + Inches(0.35), top + Inches(0.85), w - Inches(0.7),
                             height - Inches(1.1))
        d.write(frame, s.next_up, size=size, color=d.PAPER, bold=True)


def _fallback(prs, s, ctx):
    """Any slide whose layout content is missing: heading, points, takeaway."""
    slide, tone = _chrome(prs, s, ctx)
    top, height = _body(bool(s.message))
    items = s.points or ([s.definition] if s.definition else [])
    _bullets(slide, items, d.MARGIN, top + Inches(0.1), d.CONTENT_W, height, tone=tone)
    if s.message:
        _message(slide, s.message, tone)


def _credits(prs, plan: DeckPlan, ctx):
    slide = _blank(prs)
    ctx.number += 1
    _, frame = d.textbox(slide, d.MARGIN, d.HEADING_TOP, d.CONTENT_W, d.HEADING_H,
                         anchor=MSO_ANCHOR.MIDDLE)
    d.write(frame, "Image credits", size=30, bold=True, color=d.NAVY)
    _, frame = d.textbox(slide, d.MARGIN, d.BODY_TOP, d.CONTENT_W, d.BODY_H)
    for k, asset in enumerate(plan.assets):
        paragraph = d.write(frame, f"Slide {asset['slide']}: {asset['title']}", size=15,
                            bold=True, color=d.INK, first=k == 0, space_after=2)
        d.write(frame, f"{asset['author']} · {asset['licence']} · {asset['source']}",
                size=13, color=d.SLATE, first=False, space_after=10)
        del paragraph
    _, frame = d.textbox(slide, d.MARGIN, d.FOOTER_TOP, Inches(9), Inches(0.3))
    d.write(frame, ctx.footer, size=d.FOOTER_PT, color=d.MUTED)


RENDERERS = {
    "roadmap": (_roadmap, ("agenda",)), "recap": (_recap, ("points",)),
    "objectives": (_objectives, ("points",)), "concept": (_concept, ("definition",)),
    "image_focus": (_image_focus, ("points",)),
    "diagram_focus": (_diagram_focus, ("diagram",)), "process": (_process, ("steps",)),
    "comparison": (_comparison, ("comparison",)),
    "worked_example": (_worked_example, ("problem", "steps", "result")),
    "code": (_code_layout, ("code",)), "data": (_data, ("chart",)),
    "table": (_table_layout, ("table",)), "case_study": (_case_study, ("case",)),
    "question": (_question, ("questions",)),
    "misconception": (_misconception, ("misconceptions",)),
    "summary": (_summary, ("points",)), "closing": (_closing, ("points",)),
}


# ---- the previous format ------------------------------------------------------------

def upgrade_v1(spec: DeckSpec) -> DeckPlan:
    """Map a bullets-and-instruction deck onto the current layouts, losing nothing.

    The old drawing instruction becomes part of the speaker notes, where the teacher
    still sees it; nothing is invented to fill a richer layout.
    """
    slides = []
    for k, old in enumerate(spec.slides, start=1):
        bullets = list(old.bullets)
        notes = old.speaker_notes or old.heading
        if old.visual:
            notes += f"\n\nOn the board: {old.visual}"
        fields = {"id": k, "stage": "explain", "heading": old.heading, "minutes":
                  old.minutes or 0, "speaker_notes": notes, "points": bullets[:5]}
        layout = old.layout
        if layout == "title":
            fields.update(layout="title", points=[])
        elif layout == "agenda":
            agenda = []
            for bullet in bullets:
                match = re.match(r"(.+?)\s*[-–—:]\s*(\d+)\s*min", bullet)
                agenda.append({"label": (match.group(1) if match else bullet)[:40],
                               "minutes": int(match.group(2)) if match else 5})
            fields.update(layout="roadmap", points=[],
                          agenda=[AgendaItem(**a) for a in agenda])
        elif layout in ("recap", "objectives", "summary"):
            fields["layout"] = layout
        elif layout == "question":
            fields.update(layout="question", questions=bullets[:3])
        elif layout == "practice":
            fields["layout"] = "closing"
        else:
            fields.update(layout="recap" if not bullets else "concept",
                          definition=bullets[0] if bullets else old.heading,
                          points=bullets[1:4])
        slides.append(PlanSlide.model_construct(**{
            **{f: None for f in PlanSlide.model_fields},
            "steps": [], "questions": [], "misconceptions": [], "agenda": [],
            "points": [], **fields}))
    return DeckPlan.model_construct(format="deck-2", title=spec.title,
                                    subtitle=spec.subtitle, slides=slides, notes=[],
                                    assets=[])


# ---- entry point --------------------------------------------------------------------

def build_deck(spec: DeckPlan | DeckSpec, destination: str | Path, footer: str = "",
               asset_root: str | Path | None = None, class_label: str = "") -> Path:
    """Write the deck to `destination` and return the path actually written."""
    plan = upgrade_v1(spec) if isinstance(spec, DeckSpec) else spec
    path = Path(destination)
    path.parent.mkdir(parents=True, exist_ok=True)

    prs = Presentation()
    prs.slide_width = d.SLIDE_W
    prs.slide_height = d.SLIDE_H

    assets = {a["slide"]: a for a in plan.assets}
    body = [s for s in plan.slides if s.layout != "title"]
    total = len(body) + (1 if plan.assets else 0)
    ctx = Context(footer, total, assets, Path(asset_root) if asset_root else None)
    if not class_label:
        match = re.search(r"Class \d+ of \d+", footer)
        class_label = match.group(0) if match else ""

    title = next((s for s in plan.slides if s.layout == "title"), None)
    _title(prs, plan, title, ctx, class_label)
    for s in body:
        renderer, needs = RENDERERS.get(s.layout, (_fallback, ()))
        if not all(getattr(s, field, None) for field in needs):
            renderer = _fallback
        renderer(prs, s, ctx)
    if plan.assets:
        _credits(prs, plan, ctx)

    prs.save(str(path))
    return path
