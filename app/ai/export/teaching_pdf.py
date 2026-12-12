"""Rendering a validated teaching document into the PDF a teacher teaches from.

Separate from `pdf_generator.py` on purpose: that one renders lecture notes produced
from a recording, this one renders a lesson plan produced from a syllabus. They have
different sections and different readers, and merging them would mean one function
with two unrelated halves.

Everything here is layout. It takes an already-validated document and draws it, so a
malformed lesson fails upstream and never reaches the renderer.

Two things that matter for a document used in a classroom:

Text is escaped before it reaches reportlab. A `Paragraph` parses its input as mini
HTML, so a generated explanation containing "a < b" or "Student<T>" would otherwise
raise or silently drop content. `escape_note_text` is the same helper the existing
note PDF uses.

The answer key is marked and placed at the end, not beside each question, so a teacher
can print the assessment pages without handing students the answers.
"""
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    KeepTogether,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
    XPreformatted,
)

from app.ai.export.text import escape_note_text, pdf_safe

NAVY = colors.HexColor("#013057")
SLATE = colors.HexColor("#52606D")
RULE = colors.HexColor("#C8C9CA")
WASH = colors.HexColor("#F4F7FC")
WARN = colors.HexColor("#8A5A07")
WARN_WASH = colors.HexColor("#FDF8EF")


def _styles() -> dict:
    base = getSampleStyleSheet()
    return {
        "title": ParagraphStyle("DocTitle", parent=base["Title"], fontSize=21,
                                leading=26, textColor=NAVY, alignment=TA_LEFT,
                                spaceAfter=2),
        "subtitle": ParagraphStyle("DocSubtitle", parent=base["Normal"], fontSize=10.5,
                                   leading=14, textColor=SLATE, spaceAfter=10),
        "h1": ParagraphStyle("H1", parent=base["Heading1"], fontSize=14.5, leading=18,
                             textColor=NAVY, spaceBefore=15, spaceAfter=6),
        "h2": ParagraphStyle("H2", parent=base["Heading2"], fontSize=12, leading=15,
                             textColor=NAVY, spaceBefore=10, spaceAfter=4),
        "h3": ParagraphStyle("H3", parent=base["Heading3"], fontSize=10.5, leading=13,
                             textColor=SLATE, spaceBefore=7, spaceAfter=3),
        "body": ParagraphStyle("Body", parent=base["BodyText"], fontSize=10,
                               leading=15, spaceAfter=6),
        "bullet": ParagraphStyle("Bullet", parent=base["BodyText"], fontSize=10,
                                 leading=14.5, leftIndent=11, bulletIndent=2,
                                 spaceAfter=3),
        "mono": ParagraphStyle("Mono", parent=base["BodyText"], fontName="Courier",
                               fontSize=8.5, leading=11.5, leftIndent=8,
                               backColor=WASH, borderPadding=5, spaceAfter=6),
        "note": ParagraphStyle("Note", parent=base["BodyText"], fontSize=9.5,
                               leading=13.5, leftIndent=8, textColor=SLATE,
                               backColor=WASH, borderPadding=6, spaceAfter=7),
        "warn": ParagraphStyle("Warn", parent=base["BodyText"], fontSize=9.5,
                               leading=13.5, leftIndent=8, textColor=WARN,
                               backColor=WARN_WASH, borderPadding=6, spaceAfter=8),
    }


# Characters of 8.5 pt Courier that fit the code block's width on A4.
CODE_LINE_CHARS = 88


def wrap_code(text: str, width: int = CODE_LINE_CHARS) -> str:
    """Break over-long code lines by hand, keeping every line's indentation.

    Code used to go through a Paragraph, which collapses whitespace: a Python
    example printed with no indentation at all, which is wrong code. A
    preformatted block keeps it but does not wrap, so a long line is split here
    and its continuation indented four spaces further than the line it belongs to.
    """
    lines = []
    for line in text.expandtabs(4).splitlines():
        indent = len(line) - len(line.lstrip(" "))
        # Continuations never start past half the width, so every pass makes room.
        continuation = " " * min(indent + 4, width // 2)
        while len(line) > width:
            # Only spaces inside the text count, never the line's own indentation:
            # breaking there removed nothing and looped forever.
            lead = len(line) - len(line.lstrip(" "))
            cut = line.rfind(" ", lead + 1, width)
            if cut <= lead:
                cut = width
                # Never split an escaped character such as "&lt;".
                entity = line.rfind("&", max(lead + 1, cut - 6), cut)
                if entity > lead and ";" not in line[entity:cut]:
                    cut = entity
            lines.append(line[:cut].rstrip())
            line = continuation + line[cut:].lstrip()
        lines.append(line)
    return "\n".join(lines)


def _code_block(text: str, style) -> XPreformatted:
    """Code or program output, exactly as written. `text` is already escaped."""
    return XPreformatted(wrap_code(text), style)


def _bullets(story, items, style, prefix="• "):
    for item in items or []:
        if item:
            story.append(Paragraph(f"{prefix}{item}", style))


def _info_table(info: dict) -> Table:
    """Section A: the facts, from the database rather than the model."""
    rows = [
        ("Course", info.get("course")),
        ("Unit", info.get("unit")),
        ("Class", info.get("class_label")),
        ("Planned date", info.get("scheduled_on") or "Not scheduled"),
        ("Duration", info.get("duration")),
        ("Topics", info.get("topics")),
        ("Academic level", info.get("level")),
        ("Syllabus version", info.get("syllabus_version")),
    ]
    data = [[Paragraph(f"<b>{label}</b>", _styles()["body"]),
             Paragraph(str(value), _styles()["body"])]
            for label, value in rows if value]
    table = Table(data, colWidths=[38 * mm, 128 * mm], hAlign="LEFT")
    table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LINEBELOW", (0, 0), (-1, -2), 0.25, RULE),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (0, -1), 0),
    ]))
    return table


def _timing_table(timing: list, style) -> Table:
    data = [[Paragraph("<b>Minutes</b>", style), Paragraph("<b>Activity</b>", style),
             Paragraph("<b>What happens</b>", style)]]
    for block in timing:
        data.append([
            Paragraph(str(block.get("minutes", "")), style),
            Paragraph(block.get("activity", ""), style),
            Paragraph(block.get("detail") or "", style),
        ])
    table = Table(data, colWidths=[18 * mm, 48 * mm, 100 * mm], hAlign="LEFT",
                  repeatRows=1)
    table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("BACKGROUND", (0, 0), (-1, 0), WASH),
        ("LINEBELOW", (0, 0), (-1, -1), 0.25, RULE),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    return table


def _page_footer(canvas, doc, footer: str):
    canvas.saveState()
    canvas.setFont("Helvetica", 7.5)
    canvas.setFillColor(SLATE)
    canvas.drawString(20 * mm, 12 * mm, footer[:120])
    canvas.drawRightString(A4[0] - 20 * mm, 12 * mm, f"Page {canvas.getPageNumber()}")
    canvas.restoreState()


def render_teaching_pdf(document: dict, destination: str | Path,
                        footer: str = "") -> Path:
    """Write the teaching document to `destination` and return the path."""
    document = escape_note_text(pdf_safe(document))
    path = Path(destination)
    path.parent.mkdir(parents=True, exist_ok=True)
    s = _styles()

    doc = SimpleDocTemplate(
        str(path), pagesize=A4, title=document.get("title", "Teaching material"),
        author="Audaxity", rightMargin=20 * mm, leftMargin=20 * mm,
        topMargin=18 * mm, bottomMargin=20 * mm,
    )
    story: list = []
    info = document.get("class_info") or {}

    # --- A. Class information -------------------------------------------------
    story.append(Paragraph(document.get("title", "Teaching material"), s["title"]))
    story.append(Paragraph(
        f"Teaching material · {info.get('course', '')}", s["subtitle"]))
    story.append(_info_table(info))

    if document.get("capacity_warning"):
        story.append(Spacer(1, 4 * mm))
        story.append(Paragraph(
            f"<b>Capacity:</b> {document['capacity_warning']}", s["warn"]))

    objectives = info.get("objectives") or []
    if objectives:
        story.append(Paragraph("Learning objectives", s["h2"]))
        _bullets(story, objectives, s["bullet"])

    # --- B. Prerequisite knowledge -------------------------------------------
    pre = document.get("prerequisites") or {}
    if any(pre.get(key) for key in ("prior_knowledge", "recap_points",
                                    "recap_narrative")):
        story.append(Paragraph("Before this class", s["h1"]))
        if pre.get("prior_knowledge"):
            story.append(Paragraph("Students should already know", s["h3"]))
            _bullets(story, pre["prior_knowledge"], s["bullet"])
        if pre.get("recap_points"):
            story.append(Paragraph("Recap to open with", s["h3"]))
            _bullets(story, pre["recap_points"], s["bullet"])
        if pre.get("recap_narrative"):
            story.append(Paragraph(pre["recap_narrative"], s["note"]))

    # --- D. Teaching sequence (early, so a teacher sees the shape first) ------
    timing = document.get("timing") or []
    if timing:
        total = sum(int(block.get("minutes") or 0) for block in timing)
        story.append(Paragraph("Suggested teaching sequence", s["h1"]))
        story.append(Paragraph(
            f"{total} minutes planned against a {info.get('duration', '')} class.",
            s["body"]))
        story.append(_timing_table(timing, s["body"]))

    # --- C. Detailed teaching content ----------------------------------------
    story.append(PageBreak())
    story.append(Paragraph("Teaching content", s["h1"]))
    story.append(Paragraph(
        "One section per syllabus topic allocated to this class.", s["body"]))

    for index, topic in enumerate(document.get("topics") or [], 1):
        story.append(Paragraph(f"{index}. {topic.get('topic', '')}", s["h2"]))
        if topic.get("fundamentals"):
            story.append(Paragraph("Starting point", s["h3"]))
            story.append(Paragraph(topic["fundamentals"], s["body"]))
        if topic.get("terminology"):
            story.append(Paragraph("Terminology", s["h3"]))
            for term in topic["terminology"]:
                story.append(Paragraph(
                    f"<b>{term.get('term','')}</b> — {term.get('definition','')}",
                    s["bullet"]))
        if topic.get("how_it_works"):
            story.append(Paragraph("How and why it works", s["h3"]))
            story.append(Paragraph(topic["how_it_works"], s["body"]))
        if topic.get("steps"):
            story.append(Paragraph("Step by step", s["h3"]))
            for position, step in enumerate(topic["steps"], 1):
                story.append(Paragraph(f"{position}. {step}", s["bullet"], ))
        if topic.get("illustration"):
            story.append(Paragraph("Diagram or table to draw", s["h3"]))
            story.append(Paragraph(topic["illustration"], s["note"]))
        for example in topic.get("examples") or []:
            block = [Paragraph(f"Example: {example.get('description','')}", s["h3"])]
            if example.get("walkthrough"):
                block.append(Paragraph(example["walkthrough"], s["body"]))
            if example.get("code"):
                block.append(_code_block(example["code"], s["mono"]))
            if example.get("output"):
                block.append(Paragraph("Output", s["h3"]))
                block.append(_code_block(example["output"], s["mono"]))
            story.append(KeepTogether(block))
        if topic.get("misconceptions"):
            story.append(Paragraph("Common misconceptions", s["h3"]))
            _bullets(story, topic["misconceptions"], s["bullet"])
        if topic.get("real_world"):
            story.append(Paragraph("Where this is used", s["h3"]))
            _bullets(story, topic["real_world"], s["bullet"])
        story.append(Spacer(1, 3 * mm))

    # --- F. Classroom interaction --------------------------------------------
    interaction = document.get("interaction") or {}
    if any(interaction.get(key) for key in
           ("questions_to_ask", "discussion_prompts", "activities", "likely_doubts")):
        story.append(PageBreak())
        story.append(Paragraph("In the classroom", s["h1"]))
        if interaction.get("questions_to_ask"):
            story.append(Paragraph("Questions to put to the class", s["h3"]))
            _bullets(story, interaction["questions_to_ask"], s["bullet"])
        if interaction.get("discussion_prompts"):
            story.append(Paragraph("Discussion prompts", s["h3"]))
            _bullets(story, interaction["discussion_prompts"], s["bullet"])
        for activity in interaction.get("activities") or []:
            story.append(Paragraph(
                f"Activity: {activity.get('title','')} "
                f"({activity.get('minutes','')} min)", s["h3"]))
            story.append(Paragraph(activity.get("instructions", ""), s["body"]))
        if interaction.get("likely_doubts"):
            story.append(Paragraph("Doubts students raise, and the answer", s["h3"]))
            for doubt in interaction["likely_doubts"]:
                story.append(Paragraph(
                    f"<b>Q.</b> {doubt.get('doubt','')}", s["bullet"]))
                story.append(Paragraph(
                    f"<b>A.</b> {doubt.get('response','')}", s["note"]))

    # --- G. Assessment, questions first and the key afterwards ----------------
    assessment = document.get("assessment") or {}
    conceptual = assessment.get("conceptual") or []
    application = assessment.get("application") or []
    mcqs = assessment.get("mcqs") or []
    if conceptual or application or mcqs or assessment.get("homework"):
        story.append(PageBreak())
        story.append(Paragraph("End-of-class assessment", s["h1"]))
        number = 0
        for label, items in (("Conceptual", conceptual), ("Application", application)):
            if items:
                story.append(Paragraph(label, s["h3"]))
                for item in items:
                    number += 1
                    story.append(Paragraph(
                        f"{number}. {item.get('question','')}", s["bullet"]))
        if mcqs:
            story.append(Paragraph("Multiple choice", s["h3"]))
            for item in mcqs:
                number += 1
                story.append(Paragraph(
                    f"{number}. {item.get('question','')}", s["bullet"]))
                for position, option in enumerate(item.get("options") or []):
                    story.append(Paragraph(
                        f"{chr(97 + position)}) {option}", s["bullet"], ))
        homework = assessment.get("homework") or {}
        if homework.get("task"):
            story.append(Paragraph("Homework", s["h3"]))
            story.append(Paragraph(homework["task"], s["body"]))
            if homework.get("guidance"):
                story.append(Paragraph(homework["guidance"], s["note"]))

        # The key on its own page, so the assessment can be printed without it.
        story.append(PageBreak())
        story.append(Paragraph("Answer key", s["h1"]))
        story.append(Paragraph(
            "For the teacher. Print the previous pages alone to withhold it.",
            s["body"]))
        number = 0
        for item in [*conceptual, *application]:
            number += 1
            story.append(Paragraph(f"<b>{number}.</b> {item.get('answer','')}",
                                   s["bullet"]))
        for item in mcqs:
            number += 1
            story.append(Paragraph(f"<b>{number}.</b> {item.get('answer','')}",
                                   s["bullet"]))

    # --- H. Class summary -----------------------------------------------------
    summary = document.get("summary") or {}
    if any(summary.get(key) for key in
           ("key_takeaways", "definitions", "formulas", "topics_completed",
            "next_class_preview")):
        story.append(Paragraph("Class summary", s["h1"]))
        if summary.get("key_takeaways"):
            story.append(Paragraph("Key takeaways", s["h3"]))
            _bullets(story, summary["key_takeaways"], s["bullet"])
        if summary.get("definitions"):
            story.append(Paragraph("Definitions to remember", s["h3"]))
            for term in summary["definitions"]:
                story.append(Paragraph(
                    f"<b>{term.get('term','')}</b> — {term.get('definition','')}",
                    s["bullet"]))
        if summary.get("formulas"):
            story.append(Paragraph("Formulas and key results", s["h3"]))
            _bullets(story, summary["formulas"], s["bullet"])
        if summary.get("topics_completed"):
            story.append(Paragraph("Topics completed in this class", s["h3"]))
            _bullets(story, summary["topics_completed"], s["bullet"])
        if summary.get("next_class_preview"):
            story.append(Paragraph("Next class", s["h3"]))
            story.append(Paragraph(summary["next_class_preview"], s["note"]))

    generation = document.get("generation") or {}
    if generation:
        story.append(Spacer(1, 6 * mm))
        story.append(Paragraph(
            "Generated by Audaxity from the confirmed syllabus and approved teaching "
            f"plan ({generation.get('model_calls', '?')} model calls; "
            f"{generation.get('topics_explained', '?')} of "
            f"{generation.get('topics_requested', '?')} allocated topics). "
            "Review before teaching.", s["note"]))

    doc.build(story, onFirstPage=lambda c, d: _page_footer(c, d, footer),
              onLaterPages=lambda c, d: _page_footer(c, d, footer))
    return path
