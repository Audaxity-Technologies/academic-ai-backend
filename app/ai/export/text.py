from html import escape


def escape_note_text(value):
    """Treat generated/user-edited note strings as text in document markup."""
    if isinstance(value, str):
        return escape(value, quote=False)
    if isinstance(value, list):
        return [escape_note_text(item) for item in value]
    if isinstance(value, dict):
        return {key: escape_note_text(item) for key, item in value.items()}
    return value


# The PDFs use reportlab's built-in fonts (Helvetica, Courier), which draw only the
# Windows-1252 character set; anything else prints as a black box. Generated text
# is full of typographic characters outside it: a real lesson came back with
# "two‑phase" and "write‑ahead" spelled with non-breaking hyphens and printed as
# "two■phase". These are replaced with the nearest characters the fonts can draw.
PDF_REPLACEMENTS = {
    "‐": "-", "‑": "-", "‒": "-", "−": "-", "⁃": "-",
    " ": " ", " ": " ", " ": " ", " ": " ", " ": " ",
    "​": "", "⁠": "", "﻿": "",
    "→": "->", "←": "<-", "↔": "<->", "⇒": "=>", "⇔": "<=>",
    "≤": "<=", "≥": ">=", "≠": "!=", "≈": "~", "∞": "infinity",
    "∈": " in ", "∉": " not in ", "∅": "{}", "∧": " AND ",
    "∨": " OR ", "¬": "NOT ", "∀": "for all ", "∃": "there exists ",
    "✓": "", "✔": "", "✗": "x", "✘": "x",
    "′": "'", "″": '"', "∕": "/", "⁄": "/",
}


def pdf_safe(value):
    """Map characters the built-in PDF fonts cannot draw to ones they can."""
    if isinstance(value, str):
        if value.isascii():
            return value
        for original, replacement in PDF_REPLACEMENTS.items():
            if original in value:
                value = value.replace(original, replacement)
        return value
    if isinstance(value, list):
        return [pdf_safe(item) for item in value]
    if isinstance(value, dict):
        return {key: pdf_safe(item) for key, item in value.items()}
    return value
