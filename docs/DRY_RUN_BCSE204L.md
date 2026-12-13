# Dry run: a real syllabus, end to end

One VIT syllabus — `BCSE204L Design and Analysis of Algorithms`, 3 pages, 8
modules, 45 printed hours — taken from upload to a taught course **through the
product's own API**, with nothing written to the database by hand except where
this document says so. Every request is one a real teacher, student or head of
department would make, so what fails here fails for them.

Everything the app produced was checked against the PDF itself.

## What was built

| | |
| --- | --- |
| Institution | Dry Run Institute of Technology (college) |
| Head of department | `head@dryrun.example` |
| Teacher | `vikram@dryrun.example` |
| Students | `student1..3@dryrun.example` |
| Course | Design and Analysis of Algorithms, `DRIT-BCSE204L` |
| Term | Winter 2026-27, 4 Jan – 23 Apr 2027, 3 classes a week, 60 minutes |

## What the app got right

**The parse is accurate.** 20 seconds, 8 modules, 21 topics, and checked line by
line against the PDF:

| | From the PDF | From the app |
| --- | --- | --- |
| Modules | 8 | **8** |
| Module titles | — | **8 of 8 exact** |
| Hours per module | 6, 10, 5, 6, 4, 5, 7, 2 | **identical** |
| Total hours | "Total Lecture hours: 45" | **45.0** |

Topic splits are sensible — "Greedy techniques: Fractional Knapsack Problem,
Huffman coding" is one topic, not two, which is how the syllabus prints it.
Typographic characters survived: `Naïve`, `Graham's Scan`, `Jarvis' March` and
the en dashes are all intact in the stored JSON (I checked the code points, not
the console, after mistaking my terminal's `?` for data loss — see *corrections*).

**Invitation-based enrolment works.** Three invitations, three acceptances,
three enrolments, no leakage.

**The teaching plan is thoughtful.** 53 sessions with objectives, teaching notes
and dates, and assumptions written in plain English including which topics it
expects to overrun.

**The institution view works** once the course is linked: 1 course, and
`schedule_measurable: 1` — the first time that figure has been non-zero,
because this is the first course with both a syllabus and term dates.

## What happened when three classes were taught

Three transcripts were submitted as classes, deliberately shaped: module 1 in
full, module 2 only as far as dynamic programming, then a jump to module 3 —
leaving backtracking and branch & bound behind.

**The coverage mapping is discriminating, not generous.** Checked against what
each transcript actually says:

| Topic | App | Correct? |
| --- | --- | --- |
| Overview and Importance of Algorithms | covered | yes |
| Greedy: Fractional Knapsack, Huffman | covered | yes |
| Divide and Conquer: Max Subarray, Karatsuba | covered | yes |
| Dynamic programming: …, 0-1 Knapsack, **TSP** | **partially** | **yes** — TSP was never mentioned |
| Backtracking: N-Queens, Subset Sum, Graph Colouring | not covered | yes — skipped on purpose |
| Branch & Bound | not covered | yes — skipped on purpose |
| Naïve string matching, KMP, Rabin-Karp | covered | yes |
| **Suffix Trees** | **partially** | **yes** — it got one sentence |

Two "partially covered" judgements, both right, both for the reason a careful
human would give. This is the strongest thing in the run.

**"Left behind" found exactly the right two topics.** The teacher moved to
module 3 with two of module 2's topics untaught, and the dashboard says so:

```
GAP in Design Paradigms: Dynamic Programming, Backtracking…: 2 topics
   - Backtracking: N-Queens problem, Subset Sum, Graph Coloring
   - Branch & Bound: LIFO-BB and FIFO BB methods…
```

Nothing else was flagged — modules 4 to 8 are simply not reached yet, which is
the normal state of a course and is correctly silent.

**Announcements: none found**, which is correct. Those three transcripts are
pure teaching, and the extractor returned an empty list rather than inventing a
test to be useful.

**The three roles, after the teacher approved the notes:**

| | |
| --- | --- |
| Student, by module | module 1 *taught*, module 2 *in progress*, module 3 *taught*, the rest *not started*, with each class listed under its module |
| Student, by day | one day, three classes |
| Head of department | 1 course, 3 lectures, **3 published, backlog 0**, standing *fine*, measurable against a plan 1/1 |

Before approval the same head saw `backlog: 3` and standing *attention*, which
is the delivery dashboard working exactly as intended.

---

## Findings

### 1. `courses.code` is unique across the whole platform — **fixed**

`ix_courses_code` is a **globally unique index**. Creating this course as
`BCSE204L` was refused: another account already owns that code.

```
409  {"detail":"Course code already exists"}
```

Every Indian university uses the same AICTE-style codes. The second institution
to sign up cannot create BCSE204L, CSE1001 or MAT1011 — and the error gives them
no way to understand why. I worked around it with `DRIT-BCSE204L`, which is not
something a real teacher would invent.

**Fix:** make the code unique per institution, not globally.

### 2. No API puts a person into an institution — **fixed**

`POST /institutions` creates one membership: the creator's, as owner. **Nothing
else in the API ever creates a membership.** Role assignment explicitly requires
one first:

```
"User does not have an active membership in this institution"
```

and its roles are administrative only — `academic_director`, `campus_admin`,
`department_head`, `academic_coordinator`. There is no way to say "Vikram
teaches here".

So a head of department cannot add their teachers, and the institution feature
is a closed loop around whoever created it. This went unnoticed because the demo
data was seeded directly into the database.

**This is the step the dry run could not perform through the product.** I wrote
four `institution_memberships` rows by hand to continue, and that is the only
hand-written data in this run.

### 3. A real syllabus could not be confirmed as parsed — **fixed**

Module 8 of this syllabus is *Contemporary Issues, 2 hours* — with no topics
listed, which is normal for VIT: it is a guest-lecture slot. The parser read it
correctly and reported `"No topics extracted for Contemporary Issues"`.

Then confirmation was refused:

```
409  {"detail":"Every unit must have at least one topic before confirmation."}
```

A teacher uploading their own official syllabus was stopped, and had to invent
a topic for a module that deliberately has none. During the run I did exactly
that — added a topic called "Contemporary Issues" to the module called
"Contemporary Issues" — to get past it.

**Fixed.** A unit with no topics is allowed: a module with nothing listed has
nothing to cover, coverage counts the topics that exist, and this one
contributes none. A syllabus with *no topics at all* is still refused, in
different words, because there is then nothing to teach against.

Proven by uploading the same PDF again and confirming it untouched:

```
parse   -> 8 units, 21 topics, needs_review: True
confirm -> 200  CONFIRMED
```

### 4. The plan allocated more hours than the syllabus prints — **fixed**

The plan's own first assumption:

> "Every duration here comes from the hours printed in the syllabus."

The arithmetic disagreed. 53 classes came back, and my first reading called all
53 an overshoot — wrong: 5 of them are revision and assessment, which are
legitimately extra. The real overshoot was **48 lecture classes (2880 minutes)
against a 2700-minute budget** — three phantom hours, which is three classes a
teacher is told to find.

The cause was in `fit_to_hours`: `sessions = max(1, round(total / slot_minutes))`
rounded every lecture group on its own, and the roundings added up.

**Fixed.** The budget is now shared across the groups by largest remainder:
each takes the whole classes its minutes pay for, and the classes still
unallocated go to the groups with the largest unpaid fraction, so the total is
the budget. A group the model made always keeps at least one class, and when
there are more groups than classes the overshoot is real and is reported.

Proven on the same syllabus:

```
LECTURE CLASSES: 43 | minutes: 2580
budget:          2580 min = 43 slots
```

Exactly its budget. It also removed a false warning: the old plan told the
teacher the term was too short and to extend it or add a class a week. Those
phantom hours were the only reason it did not fit.

### 5. "The last 4 sessions have no date" — 5 have no date

```
"…allow about 49. The last 4 sessions have no date."
```

Sequences 49, 50, 51, 52 and 53 are undated: **five**. `calendar_capacity`
returns 49 while `session_dates` produces 48 usable dates, so the two functions
disagree by one and the sentence the teacher reads is wrong.

### 6. A student is told they have no access to a course they are enrolled in

Same course, same student, same moment:

```
200  GET /courses/{id}/syllabus/progress   → 22 topics
403  GET /courses/{id}/syllabus            → "You do not have access to this course"
```

`get_course` answers for teachers and refuses students; `get_course_for_user`
answers for both. The same split caused the recording-notice defect fixed on 12
December, so this is systemic rather than a one-off. **Every route taking a
course id should be audited for which accessor it uses.**

### 7. Guided setup never mentions the recording notice

A brand-new course cannot be recorded until the teacher confirms the class has
been told. That is deliberate and right. But the course's own **NEXT STEP** says
"Set the timetable", and the first attempt to submit a class is refused:

```
409  This class has not been told it is recorded…
```

The gate works; the onboarding path does not know about it. A teacher following
the guided setup to the letter still hits a wall at the first class.

**Fix:** put the notice in the guided setup, before the first recording.

### 8. Signing up does not sign you in

`POST /auth/register` returns the user and no token, so a new account has to
call `/auth/login` immediately afterwards. Harmless if the website does it, but
every API client has to know.

---

## Corrections to my own first reading

Recorded because they are the reason to crosscheck rather than skim.

- **I thought the hours were missing.** They are not: the preview uses `number`
  and `hours`, and I had looked for `unit_number` and `official_hours`. All
  eight are present and correct.
- **I thought the text was mojibake.** It is not: `0xEF`, `0x2019` and `0x2013`
  are the correct `ï`, `'` and `–`. My Windows console cannot print them.
- **I thought the teacher dashboard showed nulls** for plan, syllabus and
  coverage. It does not: they are nested under `plan`, `syllabus` and `coverage`
  and all correct — an approved 53-class plan, 22 topics, 0% covered, next class
  4 January.
- **I reported that the preview said `needs_review: false` while carrying four
  warnings.** It did not. `parsing_report.needs_review` was **true**; the
  `false` I quoted was `hierarchy.needs_review`, the model's own assessment of
  its extraction, which is a different field. The document did flag itself for
  review.
- **I called the whole 53-class plan an overshoot.** Five of those classes are
  revision and assessment and are properly additional; the overshoot was three
  lecture classes, not eight.

### 9. A partly-covered module reads as fully taught

`String Matching Algorithms` shows as **taught** in the student's module view,
although Suffix Trees is only *partially* covered. `course_modules.TAUGHT`
counts `partially_covered` as taught, so a module finishes while one of its
topics is half-done. A student revising from that view would think suffix trees
were dealt with.

The same constant is used for "left behind", where treating partial as taught is
right — a topic the teacher half-covered has not been skipped. The two uses want
different thresholds.

### 10. `alignment_status` is absent from the lecture list

`GET /lectures/` returns `alignment_status: null` while the database column
holds `pending`, then `completed`. Anything built on the list response cannot
show whether a class has been mapped yet.
