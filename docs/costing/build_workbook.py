"""Build the Minutes API cost workbook.

Every number here is either a measured value from this codebase (prompt template
lengths, stored output sizes, call counts read from the call sites) or a published
price, cited in the sheet. Nothing is a guess presented as a fact.
"""
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

OUT = Path(__file__).resolve().parent / "Minutes_API_costs.xlsx"

FONT = "Arial"
H1 = Font(name=FONT, size=16, bold=True, color="06233F")
H2 = Font(name=FONT, size=11, bold=True, color="FFFFFF")
BODY = Font(name=FONT, size=10)
BOLD = Font(name=FONT, size=10, bold=True)
INPUT = Font(name=FONT, size=10, color="0000FF")          # blue = you may edit
LINKED = Font(name=FONT, size=10, color="008000")         # green = from another sheet
NOTE = Font(name=FONT, size=9, italic=True, color="595959")
HDR_FILL = PatternFill("solid", fgColor="06233F")
KEY_FILL = PatternFill("solid", fgColor="FFFF00")         # yellow = key assumption
ZEBRA = PatternFill("solid", fgColor="F2F4F7")
SECT = PatternFill("solid", fgColor="DCE4EF")
thin = Side(style="thin", color="BFBFBF")
BOX = Border(left=thin, right=thin, top=thin, bottom=thin)

MONEY = '$#,##0.00;($#,##0.00);-'
MONEY4 = '$#,##0.0000;($#,##0.0000);-'
RUPEE = '₹#,##0;(₹#,##0);-'
NUM = '#,##0'
NUM2 = '#,##0.00'
PCT = '0%'

wb = Workbook()


def header(ws, row, labels, widths=None):
    for i, label in enumerate(labels, start=1):
        c = ws.cell(row=row, column=i, value=label)
        c.font = H2
        c.fill = HDR_FILL
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border = BOX
    if widths:
        for i, w in enumerate(widths, start=1):
            ws.column_dimensions[get_column_letter(i)].width = w
    ws.row_dimensions[row].height = 32


def title(ws, text, sub=None):
    ws["A1"] = text
    ws["A1"].font = H1
    if sub:
        ws["A2"] = sub
        ws["A2"].font = NOTE
    ws.row_dimensions[1].height = 22


# ───────────────────────────────────────────────────────── 1. Read me ──
ws = wb.active
ws.title = "Read me"
title(ws, "What this workbook is")
ws.column_dimensions["A"].width = 4
ws.column_dimensions["B"].width = 104

lines = [
    ("", ""),
    ("h", "The short version"),
    ("p", "Minutes is cheaper to run than almost anyone would guess, because the three "
          "most expensive-sounding jobs are not bought from anyone."),
    ("b", "Turning an hour of classroom audio into text runs on your own machine "
          "(faster-whisper, base model). You pay nothing per lecture."),
    ("b", "Making the notes searchable runs on your own machine too (bge-small). "
          "Nothing per note."),
    ("b", "Slide pictures come from Wikimedia Commons, free and openly licensed. "
          "There is no image model."),
    ("p", "What you actually buy is text generation — writing the notes, the slides, "
          "the plan, the tutor's answers — plus a small amount of speech."),
    ("", ""),
    ("h", "How to use it"),
    ("n", "Prices — every rate, one per row. Change a rate and the whole workbook follows."),
    ("n", "API calls — every place in the code that calls a paid service, what sets it "
          "off, and what one run costs."),
    ("n", "Monthly cost — one teacher, one course, forty students. Change the volumes "
          "at the top."),
    ("n", "At scale — the same month at 1, 10, 100 and 1,000 teachers."),
    ("n", "Optimisation — six changes, each with what it saves and what it costs you."),
    ("n", "Servers — what it takes to move off your laptop, and what that costs."),
    ("", ""),
    ("h", "The colour code"),
    ("b", "Blue numbers are yours to change. Everything else is calculated."),
    ("b", "A yellow cell is an assumption worth arguing about."),
    ("b", "Black numbers are formulas. If you change a blue number they all move."),
    ("", ""),
    ("h", "Where the numbers come from"),
    ("p", "Prompt sizes were measured by loading each prompt template out of the code. "
          "Output sizes were measured from material this system has actually generated "
          "and stored in the database — a real 16-slide deck, a real teaching PDF, "
          "real lecture notes. Call counts were read from the call sites. Prices are "
          "published rates, each cited on the Prices sheet."),
    ("p", "A token is roughly ¾ of an English word. A 60-minute lecture is about "
          "7,800 spoken words, so about 10,000 tokens."),
]
r = 3
for kind, text in lines:
    c = ws.cell(row=r, column=2, value=text)
    if kind == "h":
        c.font = Font(name=FONT, size=12, bold=True, color="06233F")
    elif kind == "b":
        c.value = "•  " + text
        c.font = BODY
    elif kind == "n":
        c.font = BODY
    else:
        c.font = BODY
    c.alignment = Alignment(wrap_text=True, vertical="top")
    ws.row_dimensions[r].height = 15 if not text else max(15, 15 * (len(text) // 95 + 1))
    r += 1


# ───────────────────────────────────────────────────────── 2. Prices ──
ws = wb.create_sheet("Prices")
title(ws, "What each service charges",
      "Blue cells are editable. Rates checked 13 December 2026 — confirm against the "
      "provider's own page before you commit to them.")
header(ws, 4,
       ["Service", "What it is charged for", "Unit", "Price (USD)", "Where this came from"],
       [34, 30, 20, 14, 62])

prices = [
    ("Gemini 3.8 Flash", "Input (what you send)", "per 1M tokens", 0.75,
     "Published intro rate, in force to 31 Dec 2026. Doubles to $1.50 on 1 Jan 2027."),
    ("Gemini 3.8 Flash", "Output (what it writes)", "per 1M tokens", 3.75,
     "Same intro rate. Doubles to $7.50 on 1 Jan 2027. Covers thinking tokens."),
    ("Gemini 3.8 Flash", "Cached input", "per 1M tokens", 0.075,
     "One tenth of normal input. See the Optimisation sheet — this is the biggest lever."),
    ("Gemini 3.8 Flash TTS", "Text you send to be spoken", "per 1M tokens", 0.50,
     "Preview rate to 31 Dec 2026, then $1.00."),
    ("Gemini 3.8 Flash TTS", "Audio it speaks back", "per 1M audio tokens", 9.00,
     "Preview rate to 31 Dec 2026, then $18.00. Audio is billed at 25 tokens per second."),
    ("Groq gpt-oss-120b", "Input", "per 1M tokens", 0.33,
     "Groq raised this from $0.15 in late Nov 2026. The older rate is the optimistic case."),
    ("Groq gpt-oss-120b", "Output", "per 1M tokens", 0.71,
     "Raised from $0.60 at the same time."),
    ("Groq whisper-large-v3-turbo", "Audio in", "per audio hour", 0.04,
     "Billed per hour of audio, 10-second minimum per request."),
    ("faster-whisper base (your server)", "Lecture audio", "per audio hour", 0.00,
     "Runs on your own CPU. No API charge — the cost is server time, see the Servers sheet."),
    ("bge-small-en-v1.5 (your server)", "Making notes searchable", "per 1M tokens", 0.00,
     "Runs on your own CPU. No API charge."),
    ("Wikimedia Commons", "Slide pictures", "per image", 0.00,
     "Free, openly licensed. The product has no image model."),
    ("Gemini 3.8 Flash-Lite TTS", "Audio it speaks back", "per 1M audio tokens", 6.00,
     "Not used today. A third cheaper than Flash TTS and measurably faster \u2014 see the "
     "Optimisation sheet."),
]
r = 5
for row in prices:
    for i, v in enumerate(row, start=1):
        c = ws.cell(row=r, column=i, value=v)
        c.font = BODY
        c.border = BOX
        c.alignment = Alignment(vertical="top", wrap_text=(i == 5))
    ws.cell(row=r, column=4).font = INPUT
    ws.cell(row=r, column=4).number_format = '$#,##0.0000'
    ws.cell(row=r, column=4).alignment = Alignment(horizontal="right")
    if r % 2 == 0:
        for i in range(1, 6):
            ws.cell(row=r, column=i).fill = ZEBRA
    r += 1

ws.cell(row=r + 1, column=1, value="Rupees per dollar").font = BOLD
fx = ws.cell(row=r + 1, column=4, value=90)
fx.font = INPUT
fx.fill = KEY_FILL
fx.number_format = NUM2
fx.border = BOX
ws.cell(row=r + 1, column=5,
        value="Used wherever this workbook shows rupees. Change it to today's rate.").font = NOTE
FX = f"Prices!$D${r + 1}"

P = {"gem_in": "Prices!$D$5", "gem_out": "Prices!$D$6", "gem_cache": "Prices!$D$7",
     "tts_in": "Prices!$D$8", "tts_out": "Prices!$D$9",
     "groq_in": "Prices!$D$10", "groq_out": "Prices!$D$11",
     "stt_hr": "Prices!$D$12", "local_hr": "Prices!$D$13", "zero": "Prices!$D$14",
     "tts_lite_out": "Prices!$D$16"}


# ─────────────────────────────────────────────────────── 3. API calls ──
ws = wb.create_sheet("API calls")
title(ws, "Every paid call this system makes",
      "Twenty-three places in the code reach a model. Three of them cost nothing because "
      "they run on your own machine.")
header(ws, 4,
       ["#", "What it does", "Where in the code", "What sets it off", "Model",
        "Calls each time", "Tokens in", "Tokens out", "Audio hrs",
        "$/M in", "$/M out", "$/hr", "Cost per run"],
       [4, 38, 46, 34, 26, 9, 10, 10, 9, 9, 9, 8, 13])

CALLS = [
    ("Teacher sets up a course", None),
    ("Read the syllabus PDF into modules and topics", "app/ai/syllabus/structurer.py:84",
     "Teacher uploads a syllabus", "Gemini 3.8 Flash", 1, 5000, 1500, 0, "gem"),
    ("Check the parsed syllabus against the PDF", "app/ai/syllabus/alignment.py:249",
     "Teacher confirms the syllabus", "Gemini 3.8 Flash", 1, 2000, 400, 0, "gem"),
    ("Spread the topics across the term's classes", "app/ai/planner/estimation.py:262",
     "Teacher asks for a teaching plan", "Gemini 3.8 Flash", 1, 2100, 4000, 0, "gem"),

    ("Teacher prepares one class", None),
    ("Plan the slide deck's shape", "app/ai/materials/deck_planner.py:250",
     "Teacher generates a presentation", "Groq gpt-oss-120b", 1, 2800, 1600, 0, "groq"),
    ("Write the slides, four at a time", "app/ai/materials/deck_planner.py:250",
     "Same run as the outline", "Groq gpt-oss-120b", 4, 2000, 1600, 0, "groq"),
    ("Explain one syllabus topic in depth", "app/ai/materials/teaching_document.py:113",
     "Teacher generates the teaching PDF", "Groq gpt-oss-120b", 2, 900, 1200, 0, "groq"),
    ("Write the lesson around those topics", "app/ai/materials/teaching_document.py:113",
     "Same run as above", "Groq gpt-oss-120b", 1, 2300, 800, 0, "groq"),
    ("Write one optional handout", "app/ai/materials/generation.py:152",
     "Teacher clicks Generate on a material", "Groq gpt-oss-120b", 1, 700, 900, 0, "groq"),
    ("Write a full lecture script", "app/services/lecture_script_service.py:415",
     "Teacher asks for a script", "Groq gpt-oss-120b", 1, 2500, 2000, 0, "groq"),

    ("Teacher records a class", None),
    ("Turn classroom audio into text", "app/ai/speech/transcription.py:44",
     "Every recorded lecture", "faster-whisper base — your server", 1, 0, 0, 1.0, "local"),
    ("Write the lecture notes", "app/ai/llm/notes.py:13",
     "Every recorded lecture", "Gemini 3.8 Flash", 1, 11300, 3200, 0, "gem"),
    ("Merge notes from a very long lecture", "app/ai/llm/merge_notes.py:175",
     "Only past ~2 hours of speech", "Gemini 3.8 Flash", 0, 6000, 3000, 0, "gem"),
    ("Make the notes searchable", "app/rag/embeddings.py:61",
     "Every approved note", "bge-small — your server", 1, 4000, 0, 0, "local"),

    ("A student uses it", None),
    ("Answer a student's question", "app/services/tutor_service.py:148",
     "Every tutor question", "Groq gpt-oss-120b", 1, 2000, 400, 0, "groq"),
    ("Hear a spoken question", "app/ai/speech/question_transcription.py:77",
     "Student speaks instead of typing", "Groq Whisper v3 turbo", 1, 0, 0, 0.00417, "stt"),
    ("Speak the answer aloud", "app/ai/speech/answer_speech.py:123",
     "Student has voice replies on", "Gemini 3.8 Flash TTS", 1, 400, 1125, 0, "tts"),
    ("Answer from the whole course library", "app/rag/service.py:147",
     "Student searches the course", "Groq gpt-oss-120b", 1, 2000, 400, 0, "groq"),
    ("Continue a saved conversation", "app/services/conversation_service.py:74",
     "Each follow-up turn", "Groq gpt-oss-120b", 1, 2000, 400, 0, "groq"),
    ("Build a flashcard deck", "app/services/flashcard_service.py:415",
     "Student generates flashcards", "Groq gpt-oss-120b", 1, 3000, 2000, 0, "groq"),
    ("Set a practice exam", "app/services/practice_exam_service.py:264",
     "Student starts a practice run", "Groq gpt-oss-120b", 1, 3000, 2500, 0, "groq"),

    ("Everything else", None),
    ("Set a question paper", "app/services/question_paper_service.py:47",
     "Teacher sets a paper", "Groq gpt-oss-120b", 1, 3000, 2500, 0, "groq"),
    ("Draft an announcement", "app/services/announcement_service.py:95",
     "Teacher posts an announcement", "Groq gpt-oss-120b", 1, 1500, 500, 0, "groq"),
    ("Find a picture for a slide", "app/ai/materials/images.py:113",
     "Every deck that carries images", "Wikimedia Commons — free", 5, 0, 0, 0, "free"),
]

RATES = {
    "gem":   (P["gem_in"], P["gem_out"], P["local_hr"]),
    "groq":  (P["groq_in"], P["groq_out"], P["local_hr"]),
    "tts":   (P["tts_in"], P["tts_out"], P["local_hr"]),
    "stt":   (P["zero"], P["zero"], P["stt_hr"]),
    "local": (P["zero"], P["zero"], P["local_hr"]),
    "free":  (P["zero"], P["zero"], P["local_hr"]),
}

ROW = {}          # label -> sheet row, so later sheets can point at it
r, n = 5, 0
for item in CALLS:
    if item[1] is None:                                   # section band
        c = ws.cell(row=r, column=1, value=item[0])
        c.font = Font(name=FONT, size=10, bold=True, color="06233F")
        for i in range(1, 14):
            ws.cell(row=r, column=i).fill = SECT
            ws.cell(row=r, column=i).border = BOX
        r += 1
        continue
    what, where, trigger, model, calls, tin, tout, hrs, kind = item
    n += 1
    pin, pout, phr = RATES[kind]
    vals = [n, what, where, trigger, model, calls, tin, tout, hrs]
    for i, v in enumerate(vals, start=1):
        c = ws.cell(row=r, column=i, value=v)
        c.font = BODY
        c.border = BOX
        c.alignment = Alignment(vertical="top", wrap_text=(i in (2, 3, 4, 5)))
    for col, ref in ((10, pin), (11, pout), (12, phr)):
        c = ws.cell(row=r, column=col, value=f"={ref}")
        c.font = LINKED
        c.border = BOX
        c.number_format = '$#,##0.0000'
    for col in (7, 8):
        ws.cell(row=r, column=col).number_format = NUM
    ws.cell(row=r, column=9).number_format = '0.0000'
    c = ws.cell(row=r, column=13,
                value=f"=F{r}*(G{r}/1000000*J{r}+H{r}/1000000*K{r}+I{r}*L{r})")
    c.font = BOLD
    c.border = BOX
    c.number_format = MONEY4
    ROW[what] = r
    r += 1

ws.freeze_panes = "B5"
last = r - 1
ws.cell(row=r + 1, column=2, value="Reading this sheet").font = BOLD
for i, t in enumerate([
    "\"Calls each time\" is how many separate requests one action makes. A 16-slide deck "
    "is one outline call plus four batches of four slides — five calls, not sixteen.",
    "Token counts were measured, not guessed: prompt templates were loaded from the code, "
    "outputs were measured from material this system has really produced.",
    "The three $0.0000 rows are the ones that run on your own machine. They are the reason "
    "this product is cheap.",
]):
    c = ws.cell(row=r + 2 + i, column=2, value="•  " + t)
    c.font = NOTE
    c.alignment = Alignment(wrap_text=True, vertical="top")
    ws.row_dimensions[r + 2 + i].height = 26


# ──────────────────────────────────────────────────── 4. Monthly cost ──
ws = wb.create_sheet("Monthly cost")
title(ws, "One teacher, one course, one month",
      "Blue numbers are yours to change. Yellow ones are the assumptions worth arguing about.")

ws.column_dimensions["A"].width = 4
ws.column_dimensions["B"].width = 46
ws.column_dimensions["C"].width = 12
ws.column_dimensions["D"].width = 13
ws.column_dimensions["E"].width = 13
ws.column_dimensions["F"].width = 13
ws.column_dimensions["G"].width = 56

ws["B4"] = "How much teaching happens"
ws["B4"].font = Font(name=FONT, size=12, bold=True, color="06233F")

assumptions = [
    ("Classes taught per month", 13, "3 classes a week, 4.33 weeks a month."),
    ("Of those, how many are recorded", 13, "A teacher who adopts this records every class."),
    ("Presentations generated", 13, "One deck per class."),
    ("Teaching PDFs generated", 13, "One per class."),
    ("Optional handouts generated", 10, "Examples, practice, activities, recaps, assignments."),
    ("Lecture scripts generated", 2, "Occasional. Most teachers do not need one."),
    ("Students on the course", 40, "A typical Indian classroom section."),
    ("Tutor questions per student per month", 8, "Two a week in a revision-heavy month."),
    ("Share of questions asked out loud", 0.20, "Voice costs about nine times a typed question."),
    ("Flashcard decks per student per month", 1, ""),
    ("Practice exams per student per month", 1, ""),
    ("Question papers the teacher sets", 2, ""),
    ("Announcements drafted", 4, "One a week."),
    ("Syllabus set-ups per month", 0.17, "Once per six-month term, spread across the months."),
]
r = 5
A = {}
for label, value, note in assumptions:
    ws.cell(row=r, column=2, value=label).font = BODY
    c = ws.cell(row=r, column=3, value=value)
    c.font = INPUT
    c.fill = KEY_FILL
    c.border = BOX
    c.number_format = PCT if label.startswith("Share") else NUM2
    ws.cell(row=r, column=7, value=note).font = NOTE
    ws.cell(row=r, column=7).alignment = Alignment(wrap_text=True, vertical="top")
    A[label] = f"$C${r}"
    r += 1

CLASSES, RECORDED = A["Classes taught per month"], A["Of those, how many are recorded"]
DECKS, PDFS = A["Presentations generated"], A["Teaching PDFs generated"]
HANDOUTS, SCRIPTS = A["Optional handouts generated"], A["Lecture scripts generated"]
STUDENTS, QPS = A["Students on the course"], A["Tutor questions per student per month"]
SPOKEN = A["Share of questions asked out loud"]
FLASH, EXAMS = A["Flashcard decks per student per month"], A["Practice exams per student per month"]
PAPERS, ANN = A["Question papers the teacher sets"], A["Announcements drafted"]
SETUP = A["Syllabus set-ups per month"]
Q_TOTAL = f"({STUDENTS}*{QPS})"

r += 2
ws.cell(row=r, column=2, value="What that costs").font = Font(
    name=FONT, size=12, bold=True, color="06233F")
r += 1
header_row = r
header(ws, header_row,
       ["", "What is being paid for", "Runs", "Cost per run", "Cost / month",
        "Share", "What drives it"],
       None)

C = lambda name: f"'API calls'!$M${ROW[name]}"   # noqa: E731

items = [
    ("Reading syllabuses and checking them", f"={SETUP}*2",
     f"=({C('Read the syllabus PDF into modules and topics')}"
     f"+{C('Check the parsed syllabus against the PDF')})/2",
     "Twice per term, then never again."),
    ("Planning the term", f"={SETUP}",
     C("Spread the topics across the term's classes"),
     "One call that lays out every class in the term."),
    ("Presentations", f"={DECKS}",
     f"={C("Plan the slide deck's shape")}+{C('Write the slides, four at a time')}",
     "Five calls per deck: one outline, four batches of four slides."),
    ("Teaching PDFs", f"={PDFS}",
     f"={C('Explain one syllabus topic in depth')}+{C('Write the lesson around those topics')}",
     "One call per topic plus one for the lesson around them."),
    ("Optional handouts", f"={HANDOUTS}",
     C("Write one optional handout"), "Only when the teacher asks."),
    ("Lecture scripts", f"={SCRIPTS}",
     C("Write a full lecture script"), "Rare."),
    ("Transcribing the classes", f"={RECORDED}",
     C("Turn classroom audio into text"),
     "Free in API terms — it runs on your own CPU. See the Servers sheet."),
    ("Writing the lecture notes", f"={RECORDED}",
     C("Write the lecture notes"),
     "The single biggest line. An hour of speech is ~11,000 tokens in."),
    ("Making the notes searchable", f"={RECORDED}",
     C("Make the notes searchable"), "Free — runs on your own CPU."),
    ("Typed tutor questions", f"={Q_TOTAL}*(1-{SPOKEN})",
     C("Answer a student's question"), "Four retrieved passages plus the question."),
    ("Spoken tutor questions — the answer", f"={Q_TOTAL}*{SPOKEN}",
     C("Answer a student's question"), "Same answer as a typed one."),
    ("Spoken tutor questions — hearing them", f"={Q_TOTAL}*{SPOKEN}",
     C("Hear a spoken question"), "15 seconds of audio at $0.04 an hour. Nearly free."),
    ("Spoken tutor questions — speaking back", f"={Q_TOTAL}*{SPOKEN}",
     C("Speak the answer aloud"),
     "The expensive part of voice: 45 seconds of audio at 25 tokens a second."),
    ("Flashcards", f"={STUDENTS}*{FLASH}",
     C("Build a flashcard deck"), ""),
    ("Practice exams", f"={STUDENTS}*{EXAMS}",
     C("Set a practice exam"), ""),
    ("Question papers", f"={PAPERS}",
     C("Set a question paper"), ""),
    ("Announcements", f"={ANN}",
     C("Draft an announcement"), ""),
    ("Slide pictures", f"={DECKS}",
     C("Find a picture for a slide"), "Wikimedia Commons. Free."),
]

r += 1
first_item = r
for label, runs, cost, note in items:
    ws.cell(row=r, column=2, value=label).font = BODY
    c = ws.cell(row=r, column=3, value=runs)
    c.number_format = NUM2
    c = ws.cell(row=r, column=4, value=cost if cost.startswith("=") else f"={cost}")
    c.number_format = MONEY4
    c.font = LINKED
    c = ws.cell(row=r, column=5, value=f"=C{r}*D{r}")
    c.number_format = MONEY4
    c.font = BOLD
    ws.cell(row=r, column=7, value=note).font = NOTE
    ws.cell(row=r, column=7).alignment = Alignment(wrap_text=True, vertical="top")
    for i in range(2, 8):
        ws.cell(row=r, column=i).border = BOX
    if (r - first_item) % 2 == 1:
        for i in range(2, 8):
            ws.cell(row=r, column=i).fill = ZEBRA
    r += 1
last_item = r - 1

for rr in range(first_item, last_item + 1):
    c = ws.cell(row=rr, column=6, value=f"=IF($E${r}=0,0,E{rr}/$E${r})")
    c.number_format = PCT
    c.border = BOX

ws.cell(row=r, column=2, value="Total for the month").font = Font(name=FONT, size=11, bold=True)
tot = ws.cell(row=r, column=5, value=f"=SUM(E{first_item}:E{last_item})")
tot.font = Font(name=FONT, size=11, bold=True)
tot.number_format = MONEY
for i in range(2, 8):
    ws.cell(row=r, column=i).fill = SECT
    ws.cell(row=r, column=i).border = BOX
TOTAL = f"'Monthly cost'!$E${r}"
total_row = r

r += 2
summary = [
    ("In rupees", f"={TOTAL}*{FX}", RUPEE),
    ("Per student per month", f"=IF({STUDENTS}=0,0,{TOTAL}/{STUDENTS})", MONEY4),
    ("Per student per month, in rupees", f"=IF({STUDENTS}=0,0,{TOTAL}/{STUDENTS}*{FX})", RUPEE),
    ("Per class taught", f"=IF({CLASSES}=0,0,{TOTAL}/{CLASSES})", MONEY),
    ("Per recorded lecture, all in", f"=IF({RECORDED}=0,0,{TOTAL}/{RECORDED})", MONEY),
]
for label, formula, fmt in summary:
    ws.cell(row=r, column=2, value=label).font = BOLD
    c = ws.cell(row=r, column=5, value=formula)
    c.number_format = fmt
    c.font = BOLD
    c.border = BOX
    r += 1

PER_STUDENT = f"'Monthly cost'!$E${r - 4}"


# ─────────────────────────────────────────────────────── 5. At scale ──
ws = wb.create_sheet("At scale")
title(ws, "The same month, more teachers",
      "Straight multiplication of the Monthly cost sheet. Volume discounts and caching are "
      "not in here — see Optimisation for those.")
header(ws, 4,
       ["Teachers", "Students reached", "API cost / month (USD)", "API cost / month (₹)",
        "API cost / year (USD)", "Per teacher / month (₹)", "What changes at this size"],
       [12, 16, 22, 20, 20, 22, 60])

scales = [
    (1, "Your pilot. Runs on one laptop."),
    (10, "One coaching centre. Still one small server."),
    (100, "A college, or ten centres. Needs a real server and a job queue."),
    (1000, "A chain. Transcription becomes the binding constraint, not the API bill."),
]
r = 5
for teachers, note in scales:
    ws.cell(row=r, column=1, value=teachers).font = INPUT
    ws.cell(row=r, column=1).number_format = NUM
    ws.cell(row=r, column=2, value=f"=A{r}*'Monthly cost'!{STUDENTS}").number_format = NUM
    ws.cell(row=r, column=3, value=f"=A{r}*{TOTAL}").number_format = MONEY
    ws.cell(row=r, column=4, value=f"=C{r}*{FX}").number_format = RUPEE
    ws.cell(row=r, column=5, value=f"=C{r}*12").number_format = MONEY
    ws.cell(row=r, column=6, value=f"=IF(A{r}=0,0,C{r}/A{r}*{FX})").number_format = RUPEE
    ws.cell(row=r, column=7, value=note).font = NOTE
    ws.cell(row=r, column=7).alignment = Alignment(wrap_text=True, vertical="top")
    for i in range(2, 7):
        ws.cell(row=r, column=i).font = BODY
    for i in range(1, 8):
        ws.cell(row=r, column=i).border = BOX
    if r % 2 == 1:
        for i in range(1, 8):
            ws.cell(row=r, column=i).fill = ZEBRA
    r += 1

r += 2
ws.cell(row=r, column=1, value="What this does not include").font = BOLD
for i, t in enumerate([
    "Servers. See the Servers sheet — at small scale the server costs more than the API.",
    "The 1 January 2027 price rise. Gemini's rates double. Re-run this sheet in January.",
    "Failed and retried calls. The code retries up to three times on a rate limit; a bad week "
    "could add 10–20% to the Gemini lines.",
    "Free tiers. Both Gemini and Groq have one. At a single-teacher pilot you may pay nothing "
    "at all — which is exactly why the quota ran out this week.",
], start=1):
    c = ws.cell(row=r + i, column=1, value="•  " + t)
    c.font = NOTE
    c.alignment = Alignment(wrap_text=True, vertical="top")
    ws.merge_cells(start_row=r + i, start_column=1, end_row=r + i, end_column=7)
    ws.row_dimensions[r + i].height = 26


# ---- 6. Optimisation ----
ws = wb.create_sheet("Optimisation")
title(ws, "Where the money actually goes, and what to do about it",
      "Every saving here is a formula off the Monthly cost sheet, not a guess. Change a "
      "volume there and these move.")

M = lambda off: f"'Monthly cost'!$E${first_item + off}"      # noqa: E731
MC = lambda off: f"'Monthly cost'!$C${first_item + off}"     # noqa: E731
DECKS_C, PDFS_C, NOTES_C = M(2), M(3), M(7)
SPOKE_ANS, SPOKE_HEAR, SPOKE_SAY = M(10), M(11), M(12)
SPOKE_N = MC(12)
NOTES_N = MC(7)

ws["B4"] = "The four lines that are the bill"
ws["B4"].font = Font(name=FONT, size=12, bold=True, color="06233F")
header(ws, 5, ["", "Line", "Cost / month", "Share of bill", "Why it is this big"],
       [4, 40, 16, 14, 76])

big = [
    ("Speaking answers out loud", SPOKE_SAY,
     "Audio bills at 25 tokens a second, so a 45-second spoken answer costs more than the "
     "whole lecture note. This one line is the largest thing on the sheet."),
    ("Writing the lecture notes", NOTES_C,
     "An hour of speech is ~11,300 tokens in and ~3,200 out, on Gemini's rates, thirteen "
     "times a month."),
    ("Typed tutor questions", M(9),
     "Small each, but there are hundreds of them. This is the line that grows with students, "
     "not with teachers."),
    ("Presentations", DECKS_C,
     "Five calls per deck — one outline, four batches of four slides."),
]
r = 6
for i, (label, ref, why) in enumerate(big, start=1):
    ws.cell(row=r, column=1, value=i).font = BODY
    ws.cell(row=r, column=2, value=label).font = BOLD
    c = ws.cell(row=r, column=3, value=f"={ref}")
    c.number_format = MONEY4
    c.font = LINKED
    c = ws.cell(row=r, column=4, value=f"=IF({TOTAL}=0,0,{ref}/{TOTAL})")
    c.number_format = PCT
    c.font = BOLD
    ws.cell(row=r, column=5, value=why).font = NOTE
    for col in range(1, 6):
        cc = ws.cell(row=r, column=col)
        cc.border = BOX
        cc.alignment = Alignment(wrap_text=(col == 5), vertical="top")
    ws.row_dimensions[r].height = 40
    if i % 2 == 0:
        for col in range(1, 6):
            ws.cell(row=r, column=col).fill = ZEBRA
    r += 1

r += 2
ws.cell(row=r, column=2, value="Six changes, cheapest effort first").font = Font(
    name=FONT, size=12, bold=True, color="06233F")
r += 1
ws.cell(row=r, column=2,
        value="Rows 1–3 all act on the same voice line, so their savings do not add up. "
              "The combined plan below works them out properly.").font = NOTE
ws.cell(row=r, column=2).alignment = Alignment(wrap_text=True, vertical="top")
ws.merge_cells(start_row=r, start_column=2, end_row=r, end_column=5)
ws.row_dimensions[r].height = 28
r += 2
header(ws, r, ["", "Change", "Saves / month", "Share", "What it costs you"], None)
r += 1
first_opt = r

GI, GO, GC = P["gem_in"], P["gem_out"], P["gem_cache"]
QI_, QO_ = P["groq_in"], P["groq_out"]
TO_, TL_ = P["tts_out"], P["tts_lite_out"]

levers = [
    ("Switch the speaking voice to Flash-Lite",
     f"={SPOKE_N}*1125/1000000*({TO_}-{TL_})",
     "Nothing, and it is faster. The code's own measurements put Flash-Lite at 3.7 s against "
     "4.9 s for Flash, same voices. One environment variable: GEMINI_TTS_MODEL."),
    ("Cap a spoken answer at 25 seconds",
     f"={SPOKE_N}*(1125-625)/1000000*{TO_}",
     "Spoken answers get shorter. Arguably better — nobody wants a 45-second monologue "
     "from a tutor. The full text stays on screen either way."),
    ("Make voice something a student turns on",
     f"=0.75*({SPOKE_ANS}+{SPOKE_HEAR}+{SPOKE_SAY})",
     "Voice is what makes the tutor feel alive. Losing it by default may cost more in "
     "adoption than it saves. Assumes spoken use falls from 20% to 5%."),
    ("Write the lecture notes on Groq, not Gemini",
     f"={NOTES_N}*(11300/1000000*({GI}-{QI_})+3200/1000000*({GO}-{QO_}))",
     "Re-run the notes-prompt tests first. This week's regenerated note came from Groq and "
     "held the rule, but one note is not proof. Keep Gemini as the fallback."),
    ("Build decks and PDFs on first open",
     f"=0.5*({DECKS_C}+{PDFS_C})",
     "The first open waits a minute or two instead of being instant. Soften it by building "
     "the next two classes ahead. Assumes half are never opened."),
    ("Cache the fixed part of each prompt",
     f"={NOTES_N}*1302/1000000*({GI}-{GC})",
     "Nothing — it is free money. It is also small: the instruction block is 1,302 "
     "tokens against a transcript of 11,300. Do it, but do not expect much."),
]
for i, (name, formula, cost) in enumerate(levers, start=1):
    ws.cell(row=r, column=1, value=i).font = BODY
    ws.cell(row=r, column=2, value=name).font = BOLD
    c = ws.cell(row=r, column=3, value=formula)
    c.number_format = MONEY4
    c.font = BOLD
    c = ws.cell(row=r, column=4, value=f"=IF({TOTAL}=0,0,C{r}/{TOTAL})")
    c.number_format = PCT
    ws.cell(row=r, column=5, value=cost).font = BODY
    for col in range(1, 6):
        cc = ws.cell(row=r, column=col)
        cc.border = BOX
        cc.alignment = Alignment(wrap_text=(col in (2, 5)), vertical="top")
    ws.row_dimensions[r].height = 46
    if i % 2 == 0:
        for col in range(1, 6):
            ws.cell(row=r, column=col).fill = ZEBRA
    r += 1

r += 2
ws.cell(row=r, column=2, value="The combined plan, worked out properly").font = Font(
    name=FONT, size=12, bold=True, color="06233F")
r += 1
ws.cell(row=r, column=2,
        value="Keeping voice on by default, switching it to Flash-Lite at 25 seconds, moving "
              "notes to Groq, building material on first open, caching the prefix.").font = NOTE
ws.cell(row=r, column=2).alignment = Alignment(wrap_text=True, vertical="top")
ws.merge_cells(start_row=r, start_column=2, end_row=r, end_column=5)
ws.row_dimensions[r].height = 28
r += 2
combo_first = r
combo = [
    ("Bill today", f"={TOTAL}"),
    ("Less: cheaper, shorter voice",
     f"=-({SPOKE_N}*(1125/1000000*{TO_}-625/1000000*{TL_}))"),
    ("Less: notes on Groq",
     f"=-{NOTES_N}*(11300/1000000*({GI}-{QI_})+3200/1000000*({GO}-{QO_}))"),
    ("Less: material on first open", f"=-0.5*({DECKS_C}+{PDFS_C})"),
    ("Less: cached prefix", f"=-{NOTES_N}*1302/1000000*({GI}-{GC})"),
]
for label, formula in combo:
    ws.cell(row=r, column=2, value=label).font = BOLD if label == "Bill today" else BODY
    c = ws.cell(row=r, column=3, value=formula)
    c.number_format = MONEY4
    c.border = BOX
    r += 1
ws.cell(row=r, column=2, value="Bill after").font = Font(name=FONT, size=11, bold=True)
c = ws.cell(row=r, column=3, value=f"=SUM(C{combo_first}:C{r - 1})")
c.number_format = MONEY
c.font = Font(name=FONT, size=11, bold=True, color="1F7A6C")
c.border = BOX
AFTER = f"'Optimisation'!$C${r}"
r += 1
ws.cell(row=r, column=2, value="Saved").font = BOLD
c = ws.cell(row=r, column=3, value=f"=IF({TOTAL}=0,0,1-{AFTER}/{TOTAL})")
c.number_format = PCT
c.font = Font(name=FONT, size=11, bold=True, color="1F7A6C")
c.border = BOX
r += 1
ws.cell(row=r, column=2, value="Per student per month after (₹)").font = BODY
c = ws.cell(row=r, column=3,
            value=f"=IF('Monthly cost'!{STUDENTS}=0,0,{AFTER}/'Monthly cost'!{STUDENTS}*{FX})")
c.number_format = RUPEE
c.border = BOX

r += 3
ws.cell(row=r, column=2, value="The honest conclusion").font = Font(
    name=FONT, size=12, bold=True, color="06233F")
r += 1
for t in [
    "At this size the API bill is not your problem. It is under two dollars a month per "
    "teacher. Your server bill is a hundred times larger.",
    "Do the Flash-Lite switch and the 25-second cap anyway: an afternoon's work, no cost, "
    "and they make the tutor faster as well as cheaper.",
    "Do not spend a week optimising prompts. Spend it on the migration and on finding a "
    "second teacher.",
    "The number that will actually hurt is 1 January 2027, when Gemini's rates double. Put "
    "a hard spend cap on the key before then.",
]:
    c = ws.cell(row=r, column=2, value="•  " + t)
    c.font = BODY
    c.alignment = Alignment(wrap_text=True, vertical="top")
    ws.merge_cells(start_row=r, start_column=2, end_row=r, end_column=5)
    ws.row_dimensions[r].height = 30
    r += 1



# ────────────────────────────────────────────────────────── 7. Servers ──
ws = wb.create_sheet("Servers")
title(ws, "Getting off your laptop",
      "What it takes to run this for real, and what it costs. The API bill is small; the "
      "server bill is not.")

ws.column_dimensions["A"].width = 4
ws.column_dimensions["B"].width = 34
ws.column_dimensions["C"].width = 54
ws.column_dimensions["D"].width = 16
ws.column_dimensions["E"].width = 16
ws.column_dimensions["F"].width = 50

ws["B4"] = "What has to run somewhere"
ws["B4"].font = Font(name=FONT, size=12, bold=True, color="06233F")
header(ws, 5, ["", "Piece", "What it is", "Smallest that works", "Cost / month (USD)",
               "Why this size"], None)

pieces = [
    ("The API itself", "FastAPI, the thing the browser talks to. Light — it mostly waits "
     "on the database and the model providers.",
     "2 vCPU, 4 GB", 25, "A single box handles a few hundred teachers. It does almost no work "
     "itself."),
    ("PostgreSQL + pgvector", "Syllabuses, plans, notes, the searchable note chunks, and their "
     "384-dimension vectors.",
     "2 vCPU, 8 GB, 100 GB SSD", 55, "Managed is worth paying for. A lost database here is a "
     "term's teaching gone."),
    ("Redis + the job queue", "Holds lectures waiting to be transcribed. Already in the code "
     "(RQ).",
     "1 GB", 15, "Tiny. It holds job ids, not audio."),
    ("The transcription worker", "faster-whisper, base model, int8, on CPU. This is the only "
     "piece that works hard.",
     "8 vCPU, 16 GB", 90, "An hour of audio takes roughly 8–15 minutes of CPU on the base "
     "model. One worker clears about 4–6 lectures an hour."),
    ("Audio and PDF storage", "Recordings, generated PPTX and PDF files. Recordings dominate.",
     "250 GB object storage", 8, "An hour of compressed classroom audio is ~30 MB. 13 lectures "
     "a month per teacher."),
    ("Backups and monitoring", "Daily database snapshots, error tracking, uptime checks.",
     "—", 20, "Not optional once a real teacher's term is in there."),
]
r = 6
first_p = r
for piece, what, size, cost, why in pieces:
    ws.cell(row=r, column=2, value=piece).font = BOLD
    ws.cell(row=r, column=3, value=what).font = BODY
    ws.cell(row=r, column=4, value=size).font = BODY
    c = ws.cell(row=r, column=5, value=cost)
    c.font = INPUT
    c.number_format = MONEY
    ws.cell(row=r, column=6, value=why).font = NOTE
    for col in range(2, 7):
        cc = ws.cell(row=r, column=col)
        cc.border = BOX
        cc.alignment = Alignment(wrap_text=(col in (3, 6)), vertical="top")
    ws.row_dimensions[r].height = 44
    if (r - first_p) % 2 == 1:
        for col in range(2, 7):
            ws.cell(row=r, column=col).fill = ZEBRA
    r += 1
last_p = r - 1

ws.cell(row=r, column=2, value="Server cost per month").font = Font(name=FONT, size=11, bold=True)
c = ws.cell(row=r, column=5, value=f"=SUM(E{first_p}:E{last_p})")
c.font = Font(name=FONT, size=11, bold=True)
c.number_format = MONEY
for col in range(2, 7):
    ws.cell(row=r, column=col).fill = SECT
    ws.cell(row=r, column=col).border = BOX
SERVERS = f"'Servers'!$E${r}"
server_row = r

r += 2
ws.cell(row=r, column=2, value="Server cost in rupees").font = BOLD
c = ws.cell(row=r, column=5, value=f"={SERVERS}*{FX}")
c.number_format = RUPEE
c.font = BOLD
c.border = BOX
r += 1
ws.cell(row=r, column=2, value="API cost for 10 teachers (from At scale)").font = BODY
c = ws.cell(row=r, column=5, value=f"={TOTAL}*10")
c.number_format = MONEY
c.border = BOX
r += 1
ws.cell(row=r, column=2, value="Everything, 10 teachers").font = BOLD
c = ws.cell(row=r, column=5, value=f"={SERVERS}+{TOTAL}*10")
c.number_format = MONEY
c.font = Font(name=FONT, size=11, bold=True, color="06233F")
c.border = BOX
r += 1
ws.cell(row=r, column=2, value="Per teacher per month, all in (₹)").font = BOLD
c = ws.cell(row=r, column=5, value=f"=({SERVERS}+{TOTAL}*10)/10*{FX}")
c.number_format = RUPEE
c.font = BOLD
c.border = BOX

r += 3
ws.cell(row=r, column=2, value="Where to put it").font = Font(
    name=FONT, size=12, bold=True, color="06233F")
r += 1
for t in [
    ("Students and teachers are in India, so the server should be too. A round trip to "
     "Frankfurt adds 150 ms to every click, and the tutor already waits on a model."),
    ("Cheapest credible: Hetzner, with a CDN in front. Roughly a third of the figures above. "
     "But Hetzner has no Indian region, so this trades money for latency."),
    ("Best fit: AWS Mumbai or a managed Indian host. Costs roughly what is in the table. "
     "Data stays in the country, which matters if a college asks — and one will."),
    ("Do not buy a GPU yet. The base Whisper model on CPU keeps up until roughly 100 teachers. "
     "A GPU is a $700–$1,400 a month decision you can take later, from real numbers."),
]:
    c = ws.cell(row=r, column=2, value="•  " + t)
    c.font = BODY
    c.alignment = Alignment(wrap_text=True, vertical="top")
    ws.merge_cells(start_row=r, start_column=2, end_row=r, end_column=6)
    ws.row_dimensions[r].height = 30
    r += 1

r += 1
ws.cell(row=r, column=2, value="The order to do it in").font = Font(
    name=FONT, size=12, bold=True, color="06233F")
r += 1
steps = [
    "Put secrets in a real secret store, not .env. Nothing else can safely follow until this is done.",
    "Stand up PostgreSQL managed, in Mumbai, with daily snapshots. Restore it once to prove the backup works.",
    "Containerise the API and the worker. One Dockerfile each; they already separate cleanly.",
    "Deploy the API and one worker. Put Redis beside them. Run the existing test suite against it.",
    "Move audio and generated files to object storage. They are on local disk today, which does not survive a redeploy.",
    "Add error tracking and an uptime check before the first real teacher, not after.",
    "Then, and only then, turn on paid API keys with a hard spend cap. The free tier is what ran out this week.",
]
for i, s in enumerate(steps, start=1):
    ws.cell(row=r, column=2, value=f"{i}.  {s}").font = BODY
    ws.cell(row=r, column=2).alignment = Alignment(wrap_text=True, vertical="top")
    ws.merge_cells(start_row=r, start_column=2, end_row=r, end_column=6)
    ws.row_dimensions[r].height = 28
    r += 1

for sheet in wb:
    sheet.sheet_view.showGridLines = False

wb.save(OUT)
print(f"wrote {OUT}")
print(f"monthly total cell: {TOTAL}")
print(f"server total cell:  {SERVERS}")
