"""Several classes as one document a student can print and revise from.

This is the same note rendering as a single-class PDF, under a cover page and a
contents list, with each class starting on a fresh page. It deliberately shares
`note_flowables` with `generate_pdf`: a second renderer would drift, and the one
students print would end up being whichever was last updated.

Two things it will not do:

**It covers exactly the classes the module lecture would teach.** The caller
resolves them with `resolve_sources`, so a student cannot get a PDF of material
the spoken lecture refuses to cover, and the two cannot disagree about what
"this module" means.

**It names what is missing instead of closing the gap quietly.** A class whose
notes are empty is listed on the contents page and marked, rather than dropped —
a 40-page document that silently skips class 3 is worse than one that says class
3 had nothing in it, because only the second tells the student to go and ask.
"""
from datetime import datetime
from pathlib import Path

from reportlab.lib.enums import TA_CENTER
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import PageBreak, Paragraph, Spacer

from app.ai.export.pdf_generator import build_styles, note_flowables, page_template
from app.ai.export.text import escape_note_text, pdf_safe


def _page_furniture(canvas, doc):
    """A page number on every page but the cover.

    A single class is a few pages and needs none. A whole module runs to
    dozens, and a student revising from a printout has to be able to say where
    they are.
    """
    page = canvas.getPageNumber()
    if page == 1:
        return
    canvas.saveState()
    canvas.setFont("Helvetica", 8.5)
    canvas.setFillGray(0.45)
    canvas.drawCentredString(doc.pagesize[0] / 2.0, 12 * mm, str(page))
    canvas.restoreState()


def _has_content(content: dict) -> bool:
    """Whether a note has anything a reader would call notes."""
    if not isinstance(content, dict):
        return False
    return any(
        content.get(key)
        for key in ("summary", "learning_objectives", "sections",
                    "questions_and_answers", "revision_summary")
    )


def generate_module_pdf(title: str, classes: list[dict], output_path: str,
                        *, subtitle: str = "", prepared_for: str = "") -> str:
    """Write the document.

    `classes` is an ordered list of `{"title": str, "content": dict}`, teaching
    order first — the caller's job, because the order a module is taught in is
    the lecture service's definition, not this module's.
    """
    output_file = Path(output_path)
    output_file.parent.mkdir(parents=True, exist_ok=True)

    # Once, for the whole document: map characters the built-in fonts cannot
    # draw, then escape, so a note containing < or & prints it.
    safe_title = escape_note_text(pdf_safe(title or "Course Notes"))
    safe_subtitle = escape_note_text(pdf_safe(subtitle or ""))
    safe_for = escape_note_text(pdf_safe(prepared_for or ""))
    prepared = [
        {
            "title": escape_note_text(pdf_safe(item.get("title") or "Untitled class")),
            "content": escape_note_text(pdf_safe(item.get("content") or {})),
        }
        for item in classes
    ]

    styles = build_styles()
    sheet = getSampleStyleSheet()
    cover_title = ParagraphStyle(
        "CoverTitle", parent=sheet["Title"], alignment=TA_CENTER,
        fontSize=26, leading=32, spaceAfter=6,
    )
    cover_note = ParagraphStyle(
        "CoverNote", parent=sheet["BodyText"], alignment=TA_CENTER,
        fontSize=11, leading=17, textColor="#555555",
    )
    contents_entry = ParagraphStyle(
        "ContentsEntry", parent=sheet["BodyText"], fontSize=11, leading=18,
        leftIndent=6 * mm,
    )

    story: list = [Spacer(1, 45 * mm), Paragraph(safe_title, cover_title)]
    if safe_subtitle:
        story.append(Paragraph(safe_subtitle, cover_note))
    story.append(Spacer(1, 6 * mm))

    count = len(prepared)
    story.append(Paragraph(
        f"{count} class{'' if count == 1 else 'es'}, combined for revision",
        cover_note))
    if safe_for:
        story.append(Paragraph(f"Prepared for {safe_for}", cover_note))
    story.append(Paragraph(
        datetime.now().strftime("%d %B %Y"), cover_note))

    # Contents, so a student can find one class in a long document.
    story.append(PageBreak())
    story.append(Paragraph("Contents", styles["section"]))
    for index, item in enumerate(prepared, start=1):
        empty = "" if _has_content(item["content"]) else "  (no notes yet)"
        story.append(Paragraph(
            f"{index}. {item['title']}{empty}", contents_entry))

    for index, item in enumerate(prepared, start=1):
        story.append(PageBreak())
        story.append(Paragraph(
            f"Class {index} — {item['title']}", styles["title"]))
        story.append(Spacer(1, 4 * mm))
        if _has_content(item["content"]):
            story.extend(note_flowables(item["content"], styles))
        else:
            # Said plainly, on its own page, rather than left as a gap the
            # student has to notice themselves.
            story.append(Paragraph(
                "These notes have not been written yet. Ask your teacher to "
                "publish them, and export this document again.",
                styles["body"]))

    doc = page_template(output_file)
    doc.build(story, onFirstPage=_page_furniture, onLaterPages=_page_furniture)
    return str(output_file)
