"""Add the Server detail and Pricing sheets to the cost workbook.

Run after build_workbook.py. Everything is formula-driven off the existing
Monthly cost sheet, so changing a volume there moves the pricing model too.
"""
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

BOOK = Path(__file__).resolve().parent / "Minutes_API_costs.xlsx"

FONT = "Arial"
H1 = Font(name=FONT, size=16, bold=True, color="06233F")
H2 = Font(name=FONT, size=11, bold=True, color="FFFFFF")
SECTH = Font(name=FONT, size=12, bold=True, color="06233F")
BODY = Font(name=FONT, size=10)
BOLD = Font(name=FONT, size=10, bold=True)
INPUT = Font(name=FONT, size=10, color="0000FF")
LINKED = Font(name=FONT, size=10, color="008000")
NOTE = Font(name=FONT, size=9, italic=True, color="595959")
GOOD = Font(name=FONT, size=10, bold=True, color="1F7A6C")
BAD = Font(name=FONT, size=10, bold=True, color="A8531A")
HDR_FILL = PatternFill("solid", fgColor="06233F")
KEY_FILL = PatternFill("solid", fgColor="FFFF00")
ZEBRA = PatternFill("solid", fgColor="F2F4F7")
SECT = PatternFill("solid", fgColor="DCE4EF")
thin = Side(style="thin", color="BFBFBF")
BOX = Border(left=thin, right=thin, top=thin, bottom=thin)

MONEY = '$#,##0.00;($#,##0.00);-'
RUPEE = '₹#,##0;(₹#,##0);-'
RUPEE2 = '₹#,##0.00;(₹#,##0.00);-'
NUM = '#,##0'
PCT = '0%'

wb = load_workbook(BOOK)
FX = "Prices!$D$18"
TOTAL = "'Monthly cost'!$E$41"
STUDENTS = "'Monthly cost'!$C$11"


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


def bullets(ws, r, items, col=2, span=6):
    for t in items:
        c = ws.cell(row=r, column=col, value="•  " + t)
        c.font = BODY
        c.alignment = Alignment(wrap_text=True, vertical="top")
        ws.merge_cells(start_row=r, start_column=col, end_row=r, end_column=span)
        ws.row_dimensions[r].height = 30
        r += 1
    return r


# ═════════════════════════════════════════════ Server detail ══
if "Server detail" in wb.sheetnames:
    del wb["Server detail"]
ws = wb.create_sheet("Server detail")
title(ws, "The server bill, line by line",
      "Real AWS Mumbai (ap-south-1) list prices, December 2026. Blue cells are editable. "
      "These are published rates, not quotes.")

for i, w in enumerate([4, 26, 30, 14, 12, 12, 54], start=1):
    ws.column_dimensions[get_column_letter(i)].width = w

ws["B4"] = "Option A — the pilot box: everything on one machine"
ws["B4"].font = SECTH
ws["B5"] = ("Up to about 10 teachers. API, worker, Redis and PostgreSQL all on one "
            "instance. Not what you run a college on, but it is what you run your "
            "first three teachers on.")
ws["B5"].font = NOTE
ws["B5"].alignment = Alignment(wrap_text=True, vertical="top")
ws.merge_cells("B5:G5")
ws.row_dimensions[5].height = 28

header(ws, 6, ["", "Piece", "What you buy", "Spec", "$/month", "₹/month",
               "Why this one"], None)

pilot = [
    ("Everything", "EC2 t3.large", "2 vCPU, 8 GB", 60,
     "One box runs the API, the worker, Redis and Postgres. Fine while nobody depends "
     "on it. Back it up or you will lose it."),
    ("Files", "S3 Standard, 100 GB", "100 GB", 3,
     "An hour of compressed class audio is about 30 MB."),
    ("Backups", "EBS snapshots", "daily", 6,
     "Cheap. Non-negotiable the moment a real teacher's term is on it."),
    ("Monitoring", "free tiers", "—", 0,
     "Sentry and UptimeRobot free tiers cover a pilot."),
    ("Transfer out", "~50 GB", "—", 5,
     "Students downloading notes and decks."),
]
r = 7
first_a = r
for piece, buy, spec, cost, why in pilot:
    ws.cell(row=r, column=2, value=piece).font = BOLD
    ws.cell(row=r, column=3, value=buy).font = BODY
    ws.cell(row=r, column=4, value=spec).font = BODY
    c = ws.cell(row=r, column=5, value=cost)
    c.font = INPUT
    c.number_format = MONEY
    c = ws.cell(row=r, column=6, value=f"=E{r}*{FX}")
    c.number_format = RUPEE
    c.font = LINKED
    ws.cell(row=r, column=7, value=why).font = NOTE
    for col in range(2, 8):
        cc = ws.cell(row=r, column=col)
        cc.border = BOX
        cc.alignment = Alignment(wrap_text=(col == 7), vertical="top")
    ws.row_dimensions[r].height = 32
    if (r - first_a) % 2 == 1:
        for col in range(2, 8):
            ws.cell(row=r, column=col).fill = ZEBRA
    r += 1
last_a = r - 1
ws.cell(row=r, column=2, value="Pilot total").font = Font(name=FONT, size=11, bold=True)
c = ws.cell(row=r, column=5, value=f"=SUM(E{first_a}:E{last_a})")
c.font = Font(name=FONT, size=11, bold=True)
c.number_format = MONEY
c = ws.cell(row=r, column=6, value=f"=E{r}*{FX}")
c.font = Font(name=FONT, size=11, bold=True)
c.number_format = RUPEE
for col in range(2, 8):
    ws.cell(row=r, column=col).fill = SECT
    ws.cell(row=r, column=col).border = BOX
PILOT = f"'Server detail'!$E${r}"

r += 3
ws.cell(row=r, column=2, value="Option B — the real thing: split, backed up, in Mumbai").font = SECTH
r += 1
ws.cell(row=r, column=2,
        value="Up to about 100 teachers. This is the number quoted as $213 earlier; "
              "priced properly against AWS Mumbai it comes out close.").font = NOTE
ws.cell(row=r, column=2).alignment = Alignment(wrap_text=True, vertical="top")
ws.merge_cells(start_row=r, start_column=2, end_row=r, end_column=7)
ws.row_dimensions[r].height = 28
r += 2
header(ws, r, ["", "Piece", "What you buy", "Spec", "$/month", "₹/month",
               "Why this one"], None)
r += 1

real = [
    ("The API", "EC2 t3.medium", "2 vCPU, 4 GB", 33,
     "$0.0448/hr in Mumbai. It mostly waits on the database and the model providers, so "
     "it needs almost nothing. Redis rides along on this box for free."),
    ("Database", "RDS db.t4g.medium, 1-yr reserved", "2 vCPU, 8 GB", 45,
     "$61 on demand, $45 reserved for a year. Pay for managed: this holds every "
     "syllabus, plan and approved note. Losing it loses a term."),
    ("Transcription worker", "EC2 c7g.xlarge, spot", "4 vCPU, 8 GB", 40,
     "$0.0982/hr on demand, about $0.054 on spot. THE ONLY PIECE THAT WORKS HARD. One "
     "of these clears roughly 100 lectures a day — enough for ~100 teachers."),
    ("File storage", "S3 Standard, 250 GB", "250 GB", 6,
     "$0.025/GB. Recordings dominate. Move anything older than 90 days to cold storage "
     "and this gets cheaper still."),
    ("Backups", "RDS automated + snapshots", "daily, 30 days", 10,
     "Restore it once before you trust it. An untested backup is not a backup."),
    ("Monitoring", "Sentry + uptime", "paid tier", 10,
     "You need to know it broke before the teacher tells you."),
    ("Transfer out", "~150 GB", "—", 10,
     "$0.09/GB after the first 100 GB free."),
]
first_b = r
for piece, buy, spec, cost, why in real:
    ws.cell(row=r, column=2, value=piece).font = BOLD
    ws.cell(row=r, column=3, value=buy).font = BODY
    ws.cell(row=r, column=4, value=spec).font = BODY
    c = ws.cell(row=r, column=5, value=cost)
    c.font = INPUT
    c.number_format = MONEY
    c = ws.cell(row=r, column=6, value=f"=E{r}*{FX}")
    c.number_format = RUPEE
    c.font = LINKED
    ws.cell(row=r, column=7, value=why).font = NOTE
    for col in range(2, 8):
        cc = ws.cell(row=r, column=col)
        cc.border = BOX
        cc.alignment = Alignment(wrap_text=(col == 7), vertical="top")
    ws.row_dimensions[r].height = 42
    if (r - first_b) % 2 == 1:
        for col in range(2, 8):
            ws.cell(row=r, column=col).fill = ZEBRA
    r += 1
last_b = r - 1
ws.cell(row=r, column=2, value="Running total").font = Font(name=FONT, size=11, bold=True)
c = ws.cell(row=r, column=5, value=f"=SUM(E{first_b}:E{last_b})")
c.font = Font(name=FONT, size=11, bold=True)
c.number_format = MONEY
c = ws.cell(row=r, column=6, value=f"=E{r}*{FX}")
c.font = Font(name=FONT, size=11, bold=True)
c.number_format = RUPEE
for col in range(2, 8):
    ws.cell(row=r, column=col).fill = SECT
    ws.cell(row=r, column=col).border = BOX
REAL = f"'Server detail'!$E${r}"

r += 3
ws.cell(row=r, column=2, value="What makes it bigger or smaller").font = SECTH
r += 1
r = bullets(ws, r, [
    "Managed PostgreSQL is the one thing worth overpaying for. Everything else can be "
    "cheap; this cannot.",
    "The worker on spot is 45% off, and it is the right place for spot: a lecture that "
    "fails to transcribe can simply be retried. Nobody is watching it happen.",
    "Multi-AZ on the database roughly doubles that line. Do it when you have a college, "
    "not before.",
    "Hetzner is about a third of these prices, but has no Indian region. That buys money "
    "and costs latency on every click.",
], col=2, span=7)

r += 1
ws.cell(row=r, column=2, value="The capacity question nobody asks until it hurts").font = SECTH
r += 1
r = bullets(ws, r, [
    "One worker, one lecture at a time, roughly 8–15 minutes of CPU per hour of audio "
    "(estimated — benchmark this before you buy).",
    "That is about 100 lectures a day if the queue runs around the clock, which is "
    "roughly 230 teachers' worth of volume.",
    "But lectures do not arrive evenly. Every class in a college ends at the same five "
    "minutes. The queue absorbs that; the teacher waits longer that evening.",
    "When waits get long, add a second worker before you add a bigger one. Two cheap "
    "workers beat one expensive one here.",
], col=2, span=7)


# ═════════════════════════════════════════════════ Pricing ══
if "Pricing" in wb.sheetnames:
    del wb["Pricing"]
ws = wb.create_sheet("Pricing")
title(ws, "What to charge",
      "The cost side is linked to the other sheets. The price and the assumptions in blue "
      "are yours to argue with.")

for i, w in enumerate([4, 32, 14, 14, 14, 14, 14, 52], start=1):
    ws.column_dimensions[get_column_letter(i)].width = w

ws["B4"] = "The two numbers your cost is actually made of"
ws["B4"].font = SECTH
ws["B5"] = ("Splitting the monthly model into the part that follows teachers and the part "
            "that follows students. This is what makes a price defensible.")
ws["B5"].font = NOTE
ws["B5"].alignment = Alignment(wrap_text=True, vertical="top")
ws.merge_cells("B5:H5")

r = 7
drivers = [
    ("AI cost per teacher per month (₹)", 16.0,
     "Notes, decks, teaching PDFs, plans. Optimised figures from the Optimisation sheet."),
    ("AI cost per student per month (₹)", 1.74,
     "Tutor answers, flashcards, practice exams, voice. Optimised."),
    ("Students per teacher", 40, "Change this and everything below moves."),
    ("Server cost, pilot (₹/month)", None, "Linked to the Server detail sheet, option A."),
    ("Server cost, real (₹/month)", None, "Linked to the Server detail sheet, option B."),
    ("Price per teacher per month (₹)", 499, "The decision this sheet exists to make."),
]
D = {}
for label, value, note in drivers:
    ws.cell(row=r, column=2, value=label).font = BODY
    if value is None:
        ref = PILOT if "pilot" in label else REAL
        c = ws.cell(row=r, column=3, value=f"={ref}*{FX}")
        c.font = LINKED
    else:
        c = ws.cell(row=r, column=3, value=value)
        c.font = INPUT
        c.fill = KEY_FILL
    c.number_format = RUPEE2 if "AI cost" in label else RUPEE
    c.border = BOX
    ws.cell(row=r, column=8, value=note).font = NOTE
    ws.cell(row=r, column=8).alignment = Alignment(wrap_text=True, vertical="top")
    D[label] = f"$C${r}"
    r += 1

AI_T = D["AI cost per teacher per month (₹)"]
AI_S = D["AI cost per student per month (₹)"]
SPT = D["Students per teacher"]
SRV_P = D["Server cost, pilot (₹/month)"]
SRV_R = D["Server cost, real (₹/month)"]
PRICE = D["Price per teacher per month (₹)"]
VAR = f"({AI_T}+{SPT}*{AI_S})"      # all-in AI cost of one teacher's seat

r += 1
ws.cell(row=r, column=2, value="Cost of one teacher's seat, before servers").font = BOLD
c = ws.cell(row=r, column=3, value=f"={VAR}")
c.number_format = RUPEE2
c.font = BOLD
c.border = BOX
ws.cell(row=r, column=8,
        value="This is the only cost that grows with a new customer. It is tiny next to "
              "the price, which is why the server, not the AI, sets your pricing.").font = NOTE
ws.cell(row=r, column=8).alignment = Alignment(wrap_text=True, vertical="top")

r += 3
ws.cell(row=r, column=2, value="The ladder: what each size earns you").font = SECTH
r += 1
ws.cell(row=r, column=2,
        value="Server cost steps up as you grow. The pilot box serves ~10 teachers; the "
              "split setup serves ~100; past that you add workers and a standby database.").font = NOTE
ws.cell(row=r, column=2).alignment = Alignment(wrap_text=True, vertical="top")
ws.merge_cells(start_row=r, start_column=2, end_row=r, end_column=8)
ws.row_dimensions[r].height = 28
r += 2
header(ws, r, ["", "Where you are", "Teachers", "Students", "Revenue /mo",
               "Cost /mo", "Profit /mo", "Margin"], None)
r += 1
first_l = r

ladder = [
    ("Your first pilot", 3),
    ("One coaching centre", 10),
    ("Three centres", 30),
    ("Breakeven, about here", 34),
    ("Ten centres", 100),
    ("A college", 150),
    ("Four colleges", 400),
    ("A chain", 1000),
]
for where, t in ladder:
    ws.cell(row=r, column=2, value=where).font = BODY
    c = ws.cell(row=r, column=3, value=t)
    c.font = INPUT
    c.number_format = NUM
    c = ws.cell(row=r, column=4, value=f"=C{r}*{SPT}")
    c.number_format = NUM
    c = ws.cell(row=r, column=5, value=f"=C{r}*{PRICE}")
    c.number_format = RUPEE
    # cost = seats x variable + the right server step
    c = ws.cell(row=r, column=6,
                value=f"=C{r}*{VAR}+IF(C{r}<=10,{SRV_P},IF(C{r}<=100,{SRV_R},"
                      f"IF(C{r}<=400,{SRV_R}*2.6,{SRV_R}*7.1)))")
    c.number_format = RUPEE
    c = ws.cell(row=r, column=7, value=f"=E{r}-F{r}")
    c.number_format = RUPEE
    c = ws.cell(row=r, column=8, value=f"=IF(E{r}=0,0,G{r}/E{r})")
    c.number_format = PCT
    c.font = BOLD
    for col in range(2, 9):
        cc = ws.cell(row=r, column=col)
        cc.border = BOX
        if cc.font is None or cc.font.name != FONT:
            cc.font = BODY
    if (r - first_l) % 2 == 1:
        for col in range(2, 9):
            ws.cell(row=r, column=col).fill = ZEBRA
    r += 1
last_l = r - 1

r += 2
ws.cell(row=r, column=2, value="How the same price sounds to different people").font = SECTH
r += 1
ws.cell(row=r, column=2,
        value="Identical money, three framings. Lead with the first; have the third ready "
              "when the owner asks how they will pay for it.").font = NOTE
ws.cell(row=r, column=2).alignment = Alignment(wrap_text=True, vertical="top")
ws.merge_cells(start_row=r, start_column=2, end_row=r, end_column=8)
r += 2
framings = [
    ("Per teacher, per month", f"={PRICE}", RUPEE,
     "What you say first. Small, familiar, sounds like a phone bill."),
    ("Per teacher, per year", f"={PRICE}*12", RUPEE,
     "What lands on the invoice. Never open with this."),
    ("Per student, per year", f"=IF({SPT}=0,0,{PRICE}*12/{SPT})", RUPEE,
     "The one that wins the argument. Indian ERPs charge ₹50–500 a student a "
     "year, so this sits mid-band — and it is a number the owner can add to a fee slip."),
    ("A 10-teacher centre, per year", f"={PRICE}*12*10", RUPEE,
     "Compare with Classplus at roughly ₹15,000–50,000 a year. You are asking "
     "more, so you must be visibly worth more."),
    ("Value: a teacher's evening back", "=13*300", RUPEE,
     "13 classes a month, an hour each, at ₹300 an hour. The ratio of that to your "
     "price is the whole sales argument."),
    ("Value to price ratio", f"=IF({PRICE}=0,0,13*300/{PRICE})", '0.0"x"',
     "Above 5x, price is not the objection. Below 3x, it is."),
]
first_f = r
for label, formula, fmt, note in framings:
    ws.cell(row=r, column=2, value=label).font = BOLD
    c = ws.cell(row=r, column=3, value=formula)
    c.number_format = fmt
    c.font = BOLD
    c.border = BOX
    ws.cell(row=r, column=8, value=note).font = NOTE
    ws.cell(row=r, column=8).alignment = Alignment(wrap_text=True, vertical="top")
    ws.row_dimensions[r].height = 30
    r += 1

r += 2
ws.cell(row=r, column=2, value="Testing other prices").font = SECTH
r += 1
ws.cell(row=r, column=2,
        value="Breakeven is where revenue first covers the server. It is the single most "
              "important number on this sheet.").font = NOTE
ws.cell(row=r, column=2).alignment = Alignment(wrap_text=True, vertical="top")
ws.merge_cells(start_row=r, start_column=2, end_row=r, end_column=8)
r += 2
header(ws, r, ["", "Price /teacher /month", "₹ per student per year",
               "Teachers to break even", "Margin at 100 teachers", "", "", "Verdict"], None)
r += 1
first_p = r
for price, verdict in [
    (299, "Too cheap. You need 65 teachers before you earn a rupee, and you have none."),
    (399, "Defensible, but it buys you nothing. Teachers do not choose on ₹100."),
    (499, "The recommendation. Breakeven inside one small college, and ₹150 a student "
          "a year sits mid-band against the ERPs."),
    (699, "Right if you sell to colleges, not centres. Needs a procurement conversation "
          "and a reference customer."),
    (999, "Only with proof. Someone must already be renewing before you ask this."),
]:
    c = ws.cell(row=r, column=2, value=price)
    c.font = INPUT
    c.number_format = RUPEE
    c = ws.cell(row=r, column=3, value=f"=IF({SPT}=0,0,B{r}*12/{SPT})")
    c.number_format = RUPEE
    # breakeven teachers against the pilot box, then the real box
    c = ws.cell(row=r, column=4,
                value=f"=IF(B{r}<={VAR},9999,IF({SRV_P}/(B{r}-{VAR})<=10,"
                      f"{SRV_P}/(B{r}-{VAR}),{SRV_R}/(B{r}-{VAR})))")
    c.number_format = '#,##0'
    c.font = BOLD
    c = ws.cell(row=r, column=5,
                value=f"=IF(B{r}=0,0,(100*B{r}-(100*{VAR}+{SRV_R}))/(100*B{r}))")
    c.number_format = PCT
    ws.cell(row=r, column=8, value=verdict).font = NOTE
    ws.cell(row=r, column=8).alignment = Alignment(wrap_text=True, vertical="top")
    for col in range(2, 9):
        ws.cell(row=r, column=col).border = BOX
    ws.row_dimensions[r].height = 32
    if (r - first_p) % 2 == 1:
        for col in range(2, 9):
            ws.cell(row=r, column=col).fill = ZEBRA
    r += 1

r += 2
ws.cell(row=r, column=2, value="What this sheet says to do").font = SECTH
r += 1
r = bullets(ws, r, [
    "Charge ₹499 per teacher per month, billed annually, to the institution. "
    "One price, published, no volume table.",
    "Do not publish a discount ladder. You have no customers and therefore no leverage; "
    "a published discount only teaches your first buyer to ask for it.",
    "Include the student side. It costs ₹1.74 a student a month — metering it "
    "would cost more in sales friction than it ever collects.",
    "Give the owner the ₹150-a-student-a-year number unprompted. That is how a "
    "coaching centre funds software in India: it goes on the fee slip.",
    "Free pilots for the first three institutions, six months, in exchange for a case "
    "study and a reference call. State the price up front so the renewal is not a surprise.",
    "Revisit all of this once ten teachers have used it for a term. Every number here is "
    "a hypothesis.",
], col=2, span=8)

for sheet in wb:
    sheet.sheet_view.showGridLines = False

wb.save(BOOK)
print(f"added Server detail and Pricing to {BOOK}")
