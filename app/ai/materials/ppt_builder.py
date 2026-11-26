"""Rendering a validated deck specification into a .pptx a teacher can project.

Design decisions, all of them about a real classroom rather than a document:

16:9 at 13.33 x 7.5 inches, because that is what projectors and screens in teaching
rooms are. A 4:3 deck letterboxes and wastes a third of the board.

White background with the Audaxity navy for headings. Dark-on-light survives a bright
room and a weak projector lamp; a dark theme does not.

Type is set large: 40pt headings, 20pt bullets, and the bullet size steps down only as
far as 16pt when a slide is full. A student at the back of a sixty-seat room cannot
read 12pt, so the schema caps bullets at six and this renderer never shrinks below
readable rather than fitting more on.

Speaker notes go in the notes pane, not on the slide. The explanation belongs where
the teacher can see it and the class cannot.

Nothing here calls a model. It takes an already-validated `DeckSpec` and draws it, so
a malformed deck fails validation upstream and never reaches the renderer.
"""
from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Emu, Inches, Pt

from app.schemas.class_material import DeckSpec

NAVY = RGBColor(0x01, 0x30, 0x57)
BLUE = RGBColor(0x79, 0xA6, 0xFC)
SLATE = RGBColor(0x52, 0x60, 0x6D)
INK = RGBColor(0x14, 0x24, 0x33)
PAPER = RGBColor(0xFF, 0xFF, 0xFF)
WARM = RGBColor(0xE7, 0xE3, 0xDD)

WIDTH = Inches(13.333)
HEIGHT = Inches(7.5)
MARGIN = Inches(0.9)

# What each layout is for, shown as a small label above the heading so a teacher
# flicking through the deck can see the shape of the class at a glance.
# What each layout is for, shown as a small label above the heading so a teacher
# flicking through the deck can see the shape of the class at a glance. The deck has a
# fixed shape, and these are what make it legible.
LABELS = {
    "agenda": "Today",
    "recap": "Where we left off",
    "objectives": "Objectives",
    "concept": "The idea",
    "mechanism": "How it works",
    "diagram": "On the board",
    "example": "Worked example",
    "compare": "Side by side",
    "question": "Over to you",
    "mistakes": "Commonly got wrong",
    "summary": "Summary",
    "practice": "Before next class",
    "next": "Next class",
}
# Colour groups the deck by purpose: teaching in blue, doing in green, warning in
# amber, framing in navy. Always alongside the label, never instead of it.
TEACH = RGBColor(0x1F, 0x5E, 0xA8)
DO = RGBColor(0x1F, 0x7A, 0x6C)
WARNING = RGBColor(0xA8, 0x5B, 0x11)
ACCENTS = {
    "agenda": NAVY,
    "recap": SLATE,
    "objectives": NAVY,
    "concept": TEACH,
    "mechanism": TEACH,
    "diagram": TEACH,
    "example": DO,
    "compare": TEACH,
    "question": WARNING,
    "mistakes": WARNING,
    "summary": NAVY,
    "practice": DO,
    "next": SLATE,
}


def _textbox(slide, left, top, width, height):
    box = slide.shapes.add_textbox(left, top, width, height)
    frame = box.text_frame
    frame.word_wrap = True
    return frame


def _run(paragraph, text, *, size, bold=False, color=INK, spacing=None):
    run = paragraph.add_run()
    run.text = text
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = color
    run.font.name = "Calibri"
    if spacing is not None:
        paragraph.space_after = Pt(spacing)
    return run


def _rule(slide, top, color=BLUE, width=Inches(2.2), height=Emu(45720)):
    """A short accent rule under a heading. Cheaper than an image and always renders."""
    shape = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, MARGIN, top, width, height)
    shape.fill.solid()
    shape.fill.fore_color.rgb = color
    shape.line.fill.background()
    shape.shadow.inherit = False
    return shape


def _background(slide, color=PAPER):
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = color


def _notes(slide, text: str | None) -> None:
    if text:
        slide.notes_slide.notes_text_frame.text = text


def _title_slide(prs, spec: DeckSpec, footer: str):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    _background(slide, WARM)
    frame = _textbox(slide, MARGIN, Inches(2.3), WIDTH - 2 * MARGIN, Inches(2.6))
    frame.vertical_anchor = MSO_ANCHOR.MIDDLE
    paragraph = frame.paragraphs[0]
    _run(paragraph, spec.title, size=44, bold=True, color=NAVY)
    if spec.subtitle:
        second = frame.add_paragraph()
        second.space_before = Pt(14)
        _run(second, spec.subtitle, size=20, color=SLATE)
    _rule(slide, Inches(5.1), color=NAVY, width=Inches(1.6))
    footer_frame = _textbox(slide, MARGIN, Inches(5.5), WIDTH - 2 * MARGIN, Inches(0.6))
    _run(footer_frame.paragraphs[0], footer, size=14, color=SLATE)
    return slide


def _content_slide(prs, slide_spec, footer: str, number: int):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    _background(slide)
    accent = ACCENTS.get(slide_spec.layout, BLUE)

    top = Inches(0.7)
    label = LABELS.get(slide_spec.layout)
    # A label that only repeats the heading is noise on a projected slide.
    if label and label.casefold() == slide_spec.heading.strip().casefold():
        label = None
    if label:
        label_frame = _textbox(slide, MARGIN, top, Inches(7), Inches(0.35))
        _run(label_frame.paragraphs[0], label.upper(), size=12, bold=True, color=accent)
        # The pacing, on the slide itself, right-aligned so it never collides with the
        # label. This is the part a teacher actually watches during the hour.
        if getattr(slide_spec, "minutes", None):
            badge = _textbox(slide, WIDTH - Inches(2.4), top, Inches(1.5),
                             Inches(0.35))
            badge.paragraphs[0].alignment = PP_ALIGN.RIGHT
            _run(badge.paragraphs[0], f"{slide_spec.minutes} min", size=12,
                 bold=True, color=SLATE)
        top = Inches(1.05)

    heading = _textbox(slide, MARGIN, top, WIDTH - 2 * MARGIN, Inches(1.2))
    _run(heading.paragraphs[0], slide_spec.heading, size=32, bold=True, color=NAVY)
    _rule(slide, top + Inches(1.2), color=accent)

    body_top = top + Inches(1.55)
    visual = getattr(slide_spec, "visual", None)
    bullets = slide_spec.bullets
    # With five bullets at most, the type can stay large. A slide carrying a drawing
    # instruction gives it the lower third and keeps the bullets as labels above it.
    body_height = HEIGHT - body_top - Inches(2.3 if visual else 1.0)

    if bullets:
        size = 26 if len(bullets) <= 3 else (23 if len(bullets) == 4 else 20)
        frame = _textbox(slide, MARGIN, body_top, WIDTH - 2 * MARGIN, body_height)
        for index, bullet in enumerate(bullets):
            paragraph = frame.paragraphs[0] if index == 0 else frame.add_paragraph()
            paragraph.space_after = Pt(16)
            _run(paragraph, "•  ", size=size, bold=True, color=accent)
            _run(paragraph, bullet, size=size, color=INK)

    if visual:
        box_top = HEIGHT - Inches(2.5)
        shape = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, MARGIN, box_top,
                                       WIDTH - 2 * MARGIN, Inches(1.5))
        shape.fill.solid()
        shape.fill.fore_color.rgb = WARM
        shape.line.color.rgb = accent
        shape.shadow.inherit = False
        frame = shape.text_frame
        frame.word_wrap = True
        frame.margin_left = Inches(0.25)
        frame.margin_top = Inches(0.12)
        _run(frame.paragraphs[0], "DRAW  ", size=12, bold=True, color=accent)
        _run(frame.paragraphs[0], visual, size=15, color=INK)

    page = _textbox(slide, WIDTH - Inches(1.6), HEIGHT - Inches(0.7),
                    Inches(0.9), Inches(0.4))
    page.paragraphs[0].alignment = PP_ALIGN.RIGHT
    _run(page.paragraphs[0], str(number), size=11, color=SLATE)

    foot = _textbox(slide, MARGIN, HEIGHT - Inches(0.7), Inches(9), Inches(0.4))
    _run(foot.paragraphs[0], footer, size=11, color=SLATE)
    return slide


def build_deck(spec: DeckSpec, destination: str | Path, footer: str = "") -> Path:
    """Write the deck to `destination` and return the path actually written."""
    path = Path(destination)
    path.parent.mkdir(parents=True, exist_ok=True)

    prs = Presentation()
    prs.slide_width = WIDTH
    prs.slide_height = HEIGHT

    number = 0
    for slide_spec in spec.slides:
        if slide_spec.layout == "title" and number == 0:
            _notes(_title_slide(prs, spec, footer), slide_spec.speaker_notes)
        else:
            number += 1
            _notes(_content_slide(prs, slide_spec, footer, number),
                   slide_spec.speaker_notes)

    # A deck whose first slide was not a title slide still gets one, because a
    # projected deck with no title slide looks broken in front of a class.
    if spec.slides and spec.slides[0].layout != "title":
        title = _title_slide(prs, spec, footer)
        prs.slides._sldIdLst.insert(  # noqa: SLF001 - python-pptx exposes no move API
            0, prs.slides._sldIdLst[-1]
        )
        _notes(title, None)

    prs.save(str(path))
    return path
