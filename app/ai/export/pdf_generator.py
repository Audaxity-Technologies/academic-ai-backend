"""Notes as a PDF.

`generate_pdf` writes one note. `note_flowables` is that same body without the
title, so a document covering several classes can place each one under its own
heading without a second definition of what a note looks like on paper — two
renderers would drift, and the one students actually print would be whichever
was updated last.
"""
from pathlib import Path
from app.ai.export.text import escape_note_text, pdf_safe

from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (
    SimpleDocTemplate,
    Paragraph,
    Spacer,
    PageBreak,
)


def build_styles() -> dict:
    """The paragraph styles the notes are set in."""
    styles = getSampleStyleSheet()
    return {
        "title": ParagraphStyle(
            "TitleCustom", parent=styles["Title"], alignment=TA_CENTER,
            fontSize=24, leading=30, spaceAfter=20,
        ),
        "section": ParagraphStyle(
            "SectionCustom", parent=styles["Heading2"], fontSize=16, leading=20,
            spaceBefore=15, spaceAfter=8,
        ),
        "heading": ParagraphStyle(
            "HeadingCustom", parent=styles["Heading3"], fontSize=13, leading=17,
            spaceBefore=10, spaceAfter=5,
        ),
        "body": ParagraphStyle(
            "BodyCustom", parent=styles["BodyText"], fontSize=10.5, leading=16,
            spaceAfter=8,
        ),
    }


def note_flowables(notes: dict, styles: dict) -> list:
    """One note's body: everything below its title.

    `notes` must already have been through `pdf_safe` and `escape_note_text`;
    the callers do that once for the whole document. The `<b>` and `<i>` tags
    added here are reportlab's own markup and are added *after* escaping, so a
    note containing literal angle brackets prints them rather than becoming
    markup.
    """
    section_style = styles["section"]
    heading_style = styles["heading"]
    body_style = styles["body"]
    story: list = []

    summary = notes.get("summary", "")
    if summary:
        story.append(Paragraph("Summary", section_style))
        story.append(Paragraph(summary, body_style))
        story.append(Spacer(1, 3 * mm))

    learning_objectives = notes.get("learning_objectives", [])
    if learning_objectives:
        story.append(Paragraph("Learning Objectives", section_style))
        for obj in learning_objectives:
            story.append(Paragraph(f"• {obj}", body_style))
        story.append(Spacer(1, 3 * mm))

    sections = notes.get("sections", [])
    if sections:
        story.append(Paragraph("Lecture Sections", section_style))
        for section in sections:
            heading = section.get("heading", "")
            explanation = section.get("explanation", "")

            if heading:
                story.append(Paragraph(heading, heading_style))
            if explanation:
                story.append(Paragraph(explanation, body_style))

            examples = section.get("examples", [])
            if examples:
                story.append(Paragraph("Examples", heading_style))
                for example in examples:
                    description = example.get("description", "")
                    illustration = example.get("illustration", "")
                    if description:
                        story.append(Paragraph(f"<b>{description}</b>", body_style))
                    if illustration:
                        story.append(Paragraph(illustration, body_style))

            definitions = section.get("definitions", [])
            if definitions:
                story.append(Paragraph("Definitions", heading_style))
                for definition in definitions:
                    term = definition.get("term", "")
                    definition_text = definition.get("definition", "")
                    if term:
                        story.append(
                            Paragraph(f"<b>{term}</b>: {definition_text}", body_style))

            formulas = section.get("formulas", [])
            if formulas:
                story.append(Paragraph("Formulas", heading_style))
                for formula in formulas:
                    story.append(Paragraph(f"<i>{formula}</i>", body_style))

            instructor_emphasis = section.get("instructor_emphasis", [])
            if instructor_emphasis:
                story.append(Paragraph("Instructor Emphasis", heading_style))
                for emphasis in instructor_emphasis:
                    story.append(Paragraph(f"• {emphasis}", body_style))

            common_misconceptions = section.get("common_misconceptions", [])
            if common_misconceptions:
                story.append(Paragraph("Common Misconceptions", heading_style))
                for misconception in common_misconceptions:
                    story.append(Paragraph(f"• {misconception}", body_style))

            story.append(Spacer(1, 2 * mm))

    qa = notes.get("questions_and_answers", [])
    if qa:
        story.append(Paragraph("Questions & Answers", section_style))
        for item in qa:
            question = item.get("question", "")
            answer = item.get("answer", "")
            if question:
                story.append(Paragraph(f"<b>Q:</b> {question}", body_style))
            if answer:
                story.append(Paragraph(f"<b>A:</b> {answer}", body_style))
            story.append(Spacer(1, 1 * mm))

    revision_summary = notes.get("revision_summary", "")
    if revision_summary:
        story.append(Paragraph("Revision Summary", section_style))
        story.append(Paragraph(revision_summary, body_style))

    return story


def page_template(output_file: Path) -> SimpleDocTemplate:
    return SimpleDocTemplate(
        str(output_file),
        pagesize=A4,
        rightMargin=20 * mm,
        leftMargin=20 * mm,
        topMargin=20 * mm,
        bottomMargin=20 * mm,
    )


def generate_pdf(notes: dict, output_path: str) -> str:
    notes = escape_note_text(pdf_safe(notes))

    output_file = Path(output_path)
    output_file.parent.mkdir(parents=True, exist_ok=True)

    doc = page_template(output_file)
    styles = build_styles()

    story = [
        Paragraph(notes.get("title", "Lecture Notes"), styles["title"]),
        Spacer(1, 5 * mm),
    ]
    story.extend(note_flowables(notes, styles))

    doc.build(story)

    return str(output_file)
