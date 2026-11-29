"""The Audaxity slide design system: tokens, grid, type scale and drawing primitives.

Every layout and every diagram draws through this module, so a deck is consistent by
construction rather than by each layout remembering the same numbers.

Decisions, all made for a projector in a lit lecture hall:

- 16:9 at 13.333 x 7.5 in. Projectors and screens in teaching rooms are widescreen.
- Light background, dark text. A dark theme washes out under room lights and a
  tired lamp; dark-on-light survives both.
- One brand colour (Audaxity navy) for structure, one accent (blue) for emphasis, and
  three semantic colours used only for their meaning: teal for "do", amber for
  "careful", red only on a misconception's wrong belief. No gradients, no decoration.
- Calibri for text and Consolas for code. Both ship with Microsoft Office, and
  LibreOffice substitutes metric-compatible Carlito and a monospace, so nothing
  reflows when a deck opens elsewhere.
- Type scale with a floor: 34pt headings, 24pt body, nothing a student must read below
  16pt; captions and footers at 12-13pt are for the teacher, not the back row.
- A 12-column grid inside 0.6 in margins. Layouts place content by grid columns,
  which is what keeps edges aligned slide to slide.

Text never overflows by luck. `fit_size` estimates how a run of text wraps at a given
size in a given box and steps the size down to the layout's floor; schemas upstream
bound text lengths so the floor is always enough.
"""
import math

from lxml import etree
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Emu, Inches, Pt

# ---- colour --------------------------------------------------------------------


def rgb(hex_value: str) -> RGBColor:
    return RGBColor.from_string(hex_value.lstrip("#").upper())


NAVY = rgb("0B2A4A")      # structure: headings, title slide, table headers
INK = rgb("1C2733")       # body text
SLATE = rgb("4A5868")     # secondary text
MUTED = rgb("7D8A99")     # captions, footers
LINE = rgb("D5DCE4")      # rules and borders
SURFACE = rgb("F3F5F8")   # panels
PAPER = rgb("FFFFFF")
ACCENT = rgb("2563EB")    # emphasis
ACCENT_SOFT = rgb("E3ECFD")
TEAL = rgb("0F766E")      # do: examples, practice
TEAL_SOFT = rgb("DDF2EF")
AMBER = rgb("B45309")     # careful: questions, misconceptions
AMBER_SOFT = rgb("FCEFD9")
RED = rgb("B42318")       # only for a wrong belief
RED_SOFT = rgb("FCE4E2")
CODE_BG = rgb("101828")
CODE_INK = rgb("E6EDF3")

# Fills for diagram groups: soft fill, stronger border, readable text. Ordered so the
# first two groups are always clearly distinct.
GROUP_PALETTE = [
    (rgb("E3ECFD"), rgb("2563EB"), rgb("123A8C")),
    (rgb("DDF2EF"), rgb("0F766E"), rgb("0B4F49")),
    (rgb("FCEFD9"), rgb("B45309"), rgb("7A3A07")),
    (rgb("EDE7FB"), rgb("6D4AD8"), rgb("40288C")),
    (rgb("E8EDF2"), rgb("4A5868"), rgb("1C2733")),
    (rgb("FCE7F1"), rgb("BE2A6E"), rgb("7D1747")),
]

# ---- type ----------------------------------------------------------------------

FONT = "Calibri"
MONO = "Consolas"
HEADING_PT = 34
BODY_PT = 24
SMALL_PT = 18
CAPTION_PT = 13
FOOTER_PT = 12
MIN_READ_PT = 16

# Average glyph advance as a fraction of the point size. Calibri is narrow (~0.47 on
# mixed-case English); 0.52 leaves margin for capitals, digits and bold. Consolas is
# fixed at 0.55.
CHAR_W = {FONT: 0.52, MONO: 0.55}
LINE_HEIGHT = 1.2

# ---- grid ----------------------------------------------------------------------

SLIDE_W = Inches(13.333)
SLIDE_H = Inches(7.5)
MARGIN = Inches(0.6)
CONTENT_W = SLIDE_W - 2 * MARGIN
GUTTER = Inches(0.3)
COLUMNS = 12
COL_W = (CONTENT_W - GUTTER * (COLUMNS - 1)) / COLUMNS

EYEBROW_TOP = Inches(0.42)
HEADING_TOP = Inches(0.72)
HEADING_H = Inches(1.05)
BODY_TOP = Inches(1.95)
FOOTER_TOP = Inches(7.0)
BODY_BOTTOM = Inches(6.85)
BODY_H = BODY_BOTTOM - BODY_TOP


def col_x(col: int) -> int:
    """Left edge of grid column `col` (0-based)."""
    return int(MARGIN + col * (COL_W + GUTTER))


def span_w(cols: int) -> int:
    """Width of `cols` adjacent grid columns including their gutters."""
    return int(cols * COL_W + (cols - 1) * GUTTER)


# ---- text ----------------------------------------------------------------------


def lines_needed(text: str, size_pt: float, width_emu: int, font: str = FONT) -> int:
    if not text:
        return 1
    width_pt = width_emu / 12700
    per_line = max(1, int(width_pt / (size_pt * CHAR_W.get(font, 0.52))))
    total = 0
    for paragraph in str(text).split("\n"):
        words, line_len, count = paragraph.split(" "), 0, 1
        for word in words:
            extra = len(word) + (1 if line_len else 0)
            if line_len + extra > per_line and line_len:
                count += 1
                line_len = len(word)
                # A single word longer than the line wraps by itself.
                count += max(0, math.ceil(len(word) / per_line) - 1)
            else:
                line_len += extra
        total += count
    return total


def text_height(items: list[str], size_pt: float, width_emu: int, font: str = FONT,
                spacing_pt: float = 0) -> float:
    """Height in points that `items`, one paragraph each, occupy at `size_pt`."""
    lines = sum(lines_needed(t, size_pt, width_emu, font) for t in items)
    return lines * size_pt * LINE_HEIGHT + spacing_pt * max(0, len(items) - 1)


def fit_size(items: list[str], width_emu: int, height_emu: int, max_pt: float,
             min_pt: float, font: str = FONT, spacing_ratio: float = 0.5,
             inset_emu: int = 0) -> float:
    """The largest size between min and max at which `items` fit the box."""
    usable_w = max(1, width_emu - 2 * inset_emu)
    usable_h = (height_emu - 2 * inset_emu) / 12700
    # The longest single word must fit on one line, or the renderer breaks it in the
    # middle ("Foundati / ons"). That caps the size before any height check.
    words = [w for item in items for w in str(item).split()]
    longest = max((len(w) for w in words), default=1)
    word_cap = usable_w / 12700 / (longest * CHAR_W.get(font, 0.52) * 1.05)
    size = min(max_pt, max(min_pt, math.floor(word_cap)))
    while size > min_pt:
        if text_height(items, size, usable_w, font, size * spacing_ratio) <= usable_h:
            return size
        size -= 1
    return min_pt


def textbox(slide, left, top, width, height, *, anchor=MSO_ANCHOR.TOP, inset=0,
            wrap=True):
    box = slide.shapes.add_textbox(int(left), int(top), int(width), int(height))
    frame = box.text_frame
    frame.word_wrap = wrap
    frame.auto_size = MSO_AUTO_SIZE.NONE
    frame.vertical_anchor = anchor
    for side in ("margin_left", "margin_right", "margin_top", "margin_bottom"):
        setattr(frame, side, int(inset))
    return box, frame


def run(paragraph, text, *, size, bold=False, color=INK, font=FONT, italic=False):
    r = paragraph.add_run()
    r.text = text
    r.font.size = Pt(size)
    r.font.bold = bold
    r.font.italic = italic
    r.font.color.rgb = color
    r.font.name = font
    return r


def write(frame, text, *, size, bold=False, color=INK, font=FONT,
          align=PP_ALIGN.LEFT, first=True, space_after=0, italic=False):
    """Write one paragraph into `frame`, reusing its empty first paragraph."""
    paragraph = frame.paragraphs[0] if first else frame.add_paragraph()
    paragraph.alignment = align
    paragraph.space_after = Pt(space_after)
    paragraph.line_spacing = 1.05
    run(paragraph, text, size=size, bold=bold, color=color, font=font, italic=italic)
    return paragraph


def bullet(paragraph, kind: str, color: RGBColor, size_pt: float,
           indent_emu: int = 0):
    """Give a paragraph a real list marker, so PowerPoint itself flows the list.

    Separate text boxes per item looked identical until an estimate of line wrapping
    was wrong, and then gaps between items went uneven. Native bullets and numbering
    are laid out by the renderer, in PowerPoint and LibreOffice alike.
    """
    p_pr = paragraph._p.get_or_add_pPr()  # noqa: SLF001 - no public bullet API
    indent = indent_emu or int(size_pt * 12700 * 1.5)
    p_pr.set("marL", str(indent))
    p_pr.set("indent", str(-indent))
    for tag in ("a:buClr", "a:buSzPct", "a:buFont", "a:buChar", "a:buAutoNum",
                "a:buNone"):
        for old in p_pr.findall(qn(tag)):
            p_pr.remove(old)
    colour = etree.SubElement(p_pr, qn("a:buClr"))
    etree.SubElement(colour, qn("a:srgbClr")).set("val", str(color))
    if kind == "number":
        etree.SubElement(p_pr, qn("a:buFont")).set("typeface", FONT)
        auto = etree.SubElement(p_pr, qn("a:buAutoNum"))
        auto.set("type", "arabicPeriod")
    else:
        etree.SubElement(p_pr, qn("a:buSzPct")).set("val", "100000")
        font = etree.SubElement(p_pr, qn("a:buFont"))
        font.set("typeface", "Segoe UI Symbol" if kind == "check" else "Arial")
        etree.SubElement(p_pr, qn("a:buChar")).set(
            "char", "✓" if kind == "check" else "•")
    return paragraph


# ---- shapes --------------------------------------------------------------------


def no_shadow(shape):
    shape.shadow.inherit = False
    return shape


def rect(slide, left, top, width, height, *, fill=None, line=None, line_w=1.0,
         shape=MSO_SHAPE.RECTANGLE, radius=None):
    s = slide.shapes.add_shape(shape, int(left), int(top), int(width), int(height))
    if fill is None:
        s.fill.background()
    else:
        s.fill.solid()
        s.fill.fore_color.rgb = fill
    if line is None:
        s.line.fill.background()
    else:
        s.line.color.rgb = line
        s.line.width = Pt(line_w)
    if radius is not None and shape == MSO_SHAPE.ROUNDED_RECTANGLE:
        # Corner radius as a fraction of the shorter side; small radii read as
        # designed, large ones as clip art.
        s.adjustments[0] = radius
    no_shadow(s)
    frame = s.text_frame
    frame.word_wrap = True
    frame.auto_size = MSO_AUTO_SIZE.NONE
    return s


def label_shape(shape, text, *, size, color=INK, bold=False, align=PP_ALIGN.CENTER,
                anchor=MSO_ANCHOR.MIDDLE, inset=Inches(0.06), font=FONT,
                detail=None, detail_size=None, detail_color=None):
    frame = shape.text_frame
    frame.vertical_anchor = anchor
    for side in ("margin_left", "margin_right", "margin_top", "margin_bottom"):
        setattr(frame, side, int(inset))
    write(frame, text, size=size, bold=bold, color=color, align=align, font=font)
    if detail:
        write(frame, detail, size=detail_size or max(11, size - 4),
              color=detail_color or SLATE, align=align, first=False)
    return frame


def hline(slide, left, top, width, *, color=LINE, weight=1.0):
    connector = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, int(left), int(top),
                                           int(left + width), int(top))
    connector.line.color.rgb = color
    connector.line.width = Pt(weight)
    return connector


def _arrowhead(line, end: str = "tail", kind: str = "triangle"):
    ln = line._get_or_add_ln()  # noqa: SLF001 - python-pptx exposes no arrowhead API
    tag = qn(f"a:{end}End")
    for old in ln.findall(tag):
        ln.remove(old)
    head = etree.SubElement(ln, tag)
    head.set("type", kind)
    head.set("w", "med")
    head.set("len", "med")


def dash(line, style: str = "dash"):
    ln = line._get_or_add_ln()  # noqa: SLF001
    for old in ln.findall(qn("a:prstDash")):
        ln.remove(old)
    element = etree.SubElement(ln, qn("a:prstDash"))
    element.set("val", style)


def arrow(slide, x1, y1, x2, y2, *, color=SLATE, weight=1.75, head=True,
          both=False, dashed=False, elbow=False):
    kind = MSO_CONNECTOR.ELBOW if elbow else MSO_CONNECTOR.STRAIGHT
    connector = slide.shapes.add_connector(kind, int(x1), int(y1), int(x2), int(y2))
    connector.line.color.rgb = color
    connector.line.width = Pt(weight)
    if dashed:
        dash(connector.line)
    if head:
        _arrowhead(connector.line, "tail")
    if both:
        _arrowhead(connector.line, "head")
    return connector


def pill(slide, left, top, text, *, fill=ACCENT_SOFT, color=ACCENT, size=13,
         bold=True, height=Inches(0.36), pad=Inches(0.16)):
    """A small rounded tag sized to its text."""
    width = int(len(text) * size * CHAR_W[FONT] * 12700 * 1.05 + 2 * pad)
    shape = rect(slide, left, top, width, height, fill=fill,
                 shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.5)
    label_shape(shape, text, size=size, color=color, bold=bold, inset=0)
    return shape, width


def emu(value) -> int:
    return int(value)


__all__ = [name for name in dir() if not name.startswith("_")] + ["Emu"]
