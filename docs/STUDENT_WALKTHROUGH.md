# Using Minutes as a JEE aspirant

What follows is a record of signing in as a student at a coaching institute and trying to
actually prepare, rather than touring the features. Four defects turned up that only
appear when you use the product in order, and one thing was missing that no amount of
bug-fixing would have supplied.

The account was `aspirant1@demo-coaching.example`, enrolled on one physics course at a
`JEE Advanced 2027` programme.

## The first problem was that there was nothing to study

Every one of the ten course tabs existed and worked. Every one was empty. The home screen
had six panels and all six said some version of "nothing yet":

> Nothing is waiting for you · Nothing planned for today · Nothing opened yet · Nothing
> measured yet · Nothing is reading as weak · No dates entered

The honesty is right — the alternative is inventing a score — but it means a new student
has no way in, and it means none of the features can be assessed. A demo with one note
about quadratic equations can show the notes reader; it cannot show revision, because
revision is about several lectures at once.

So `scripts/seed_jee_physics.py` writes one coherent unit: **Rotational Motion**, four
lectures in teaching order, spread over the previous fortnight so dates mean something.
Moment of inertia, then torque, then angular momentum, then rolling — chosen because
lecture four genuinely depends on one and three, which is what makes a combined view
necessary rather than merely tidy. Every note uses the whole format, so 23 formulas, 12
definitions, 9 emphasis points and 9 misconceptions exist to be consolidated.

These are teaching materials. No mastery, answer or score is seeded, because that would
be a claim about a student that no one has earned.

## Four defects, in the order they were hit

### 1. One note without a diagram took down the entire library

Opening the course after seeding gave:

> Cannot reach Audaxity. Check that the backend is running and try again.

The backend was running. `GET /notes/course/{id}` was returning 500:

    ResponseValidationError: 3 validation errors
      ('response', 1, 'content', 'sections', 1, 'diagram'): Field required

`NoteSection.diagram` was a required field. Most sections do not have a diagram and never
did — the reader has always handled its absence by leaving it out. But because the
*response model* demanded one, a single ordinary section without a diagram failed
validation for the whole list, and the student lost **every** note in the course, not the
one that was incomplete.

`learning_objectives` and `questions_and_answers` had the same shape of problem. All are
now optional. The principle: a response model describes what a note *happens* to contain,
not what it must contain, and the least complete note in a course should never be able to
take down the rest.

### 2. Flashcard generation failed every time, with no reason recorded

The revision path was unusable: four attempts, four `502`s. The log said only

    Flashcard generation failed for course ... (ValidationError)

which is the same undiagnosable logging already fixed once for lecture scripts — the type
without the reason. Logging the reason turned one mystery into two concrete bugs:

**The model answered `kind: "qa"`.** The prompt asks for "question_answer flashcards" and
never states that the field must contain exactly that string, so the whole batch was
rejected. Fixed in the prompt, and `GeneratedCard` now reads the obvious synonyms. The
kind decides how a card is displayed, so interpreting it is safe — and `CardCreate`, which
a person fills in, deliberately does **not** coerce: a human picking from a list deserves
an error, not a silent reinterpretation.

**Every card was discarded for its punctuation.** Each generated card must quote
`evidence` that appears in the source, which is what stops a card asserting something the
notes never said. The check was an exact substring match, and the model straightens
typography as it copies — curly apostrophes become straight, em dashes become hyphens. The
notes were typed with the real characters. So every card failed, and the student saw a
502. The requirement is unchanged; the comparison now normalises both sides the same way.
Invented evidence still fails, which is tested.

With both fixed: **14 cards across the four lectures**, and the home screen's "what to do
next" went from "Nothing is waiting for you" to "14 flashcards due".

### 3. The home screen claimed history it did not have

`continue_learning` is documented as "what the student last had open, so they can pick it
back up", and the home screen rendered it under **Continue learning**. It orders notes by
`Note.updated_at` — when the *teacher* last edited the file. Nothing in this system records
which notes a student has opened; there is no such table and no such column.

So a student who had never opened anything was shown four notes and invited to resume
them. That is the fabricated personal analytic this project refuses everywhere else,
arrived at by accident rather than intent.

The data is worth keeping — "what is new in your courses" deserves a panel — so the data
stayed and the claim was corrected. The panel is now **Latest from your teacher**, and the
response separates three different facts that were previously one:

| Field | Means |
| --- | --- |
| `has_history` | This student has their own practice set. Real personal history. |
| `has_material` | A teacher has published notes. Says nothing about the student. |
| `notes_are_personal` | Always `false`, so the interface cannot drift back. |

Answering "what have I not read yet" honestly needs per-student view records. That is a
new table, not a reinterpretation of this one, and it is listed below rather than faked.

### 4. "Generate cards" did nothing, silently

Clicking it with no source selected fires no request and shows no message — the required
`<select>` is empty and the failure is invisible. A student concludes the button is
broken. Recorded here rather than fixed, because it is a form-validation pattern that
wants fixing across the application at once rather than in this one place.

## What was missing: one document for the whole course

This is the gap that no bug-fix would have closed, and it is the one that matters most
the night before a paper.

Everything in the student application is organised **per lecture**. That is correct while
a course is being taught and useless when it is being revised. With four lectures behind
me and one evening left, I do not want four documents, each with its own formulas buried
three sections deep. I want the formula sheet on one page.

`GET /api/v1/courses/{id}/revision` now returns the course as a single document, and the
course has a **Revision Sheet** tab — placed second, immediately after Materials, because
a student under time pressure should not hunt past eight tabs for it.

For the seeded unit:

> 4 lectures · 23 formulas · 12 definitions · 9 common mistakes · about 8 minutes to read

Four views: *Everything*, *Formula sheet*, *Where marks go*, *By lecture*. Plus Print,
with stylesheet rules that strip the interface and open every collapsed section, because
students revise on paper and a formula sheet that silently drops half its content when
printed is worse than none.

### Three decisions that define it

**No model call.** It is assembled by rearranging stored, teacher-approved notes. That
makes it instant, free, repeatable, and incapable of inventing a formula on the evening
before an examination — which is exactly when a plausible-looking invention would do the
most damage. The page says so, in a line that is always visible:

> Built from your teacher's approved notes, rearranged — nothing here is generated, and
> every item says which lecture it came from.

**Nothing is ranked.** There is no "high yield" badge. That would be a claim about a paper
nobody here has seen. What the teacher stressed is shown as exactly that — *what the
teacher stressed* — which is a fact about the notes rather than a prediction. The one
signal of importance that does not require inventing one is also shown: an item taught in
two lectures is marked **taught again**.

**Everything is attributable.** Every formula, definition, emphasis point and misconception
names the lecture and section it came from, so a student who distrusts a line can go and
read it in context. Clicking a lecture in the outline opens that lecture's own notes.

Deduplication is by meaning, not by string: `I = \tfrac{1}{2}MR^2` and
`I = \frac{1}{2} M R^2` are one result written two ways, so the sheet lists it once and
cites both lectures. Formulas are always *displayed* exactly as the teacher wrote them —
normalisation is only ever for comparing.

Lectures are ordered by teaching order, ascending. The repository returns notes newest
first, which is right for "what is new" and wrong here: lecture four assumes lecture one.

## The scenarios, honestly assessed

**The night before the paper.** Served. Revision Sheet → *Where marks go* reads the nine
things the teacher said cost marks and the nine recorded misconceptions, every one
attributed, in about two minutes. Then *Formula sheet* for the 23 formulas. Printable.

**The day I was absent.** Served, by the **Catch Up** tab described below.

**Combined notes.** Asked directly, and the answer was no. Now yes, as above.

## Catch Up: what was taught while you were away

Built after the walkthrough above, and the design question that mattered was not what to
show but **who supplies the dates**.

The system holds no attendance records and no history of which notes anyone has opened. A
page that announced "you missed these three lectures" would be asserting something about
the student that nobody knows — the same fault as the dashboard in §3, dressed up as
helpfulness. So the student says "I was away from the 6th to the 8th" and the app answers
"here is what was taught then". The claim stays theirs, and every word of output is about
teaching rather than attendance. There is a test that greps the whole response for
"absent", "you missed", "attendance" and similar, so that line cannot be crossed by
accident later.

Four presets — Yesterday, Last 3 days, Last week, Last 2 weeks — plus two date fields,
because typing two dates to ask about yesterday is silly and a two-week illness needs the
fields.

### What it shows, and why in that order

For each lecture in the window:

1. **When it was taught, and how long the notes take to read.** Counted from the words
   actually in the note at a deliberately unhurried 150 wpm. A student with forty minutes
   can tell whether this fits; an underestimate would be worse than useless.
2. **What the teacher stressed**, then **where people go wrong**. These come before the
   section headings and the formula counts, on purpose. Being in the room mostly means
   hearing which things the lecturer repeated and which mistakes cost marks — that is the
   part which does not survive in the written notes unless something points at it. A
   student who reads only these two boxes has recovered most of what they lost.
3. What they should be able to do, and what the lecture contains.
4. **A route through it**: read the notes → have it explained aloud → review flashcards →
   answer questions.

### The route says what is ready

Each step reports whether it starts immediately or needs something made first, because
"this takes a moment to prepare" is useful information and a missing button is not:

> Have it explained aloud — *Takes a moment to write the first time you ask.*
> Review 3 flashcards — *Already made for this lecture.*
> Answer practice questions — *The notes carry 2 questions to check yourself against.*

Flashcard counts are this student's own cards, filtered by `user_id`. Another student's
deck is neither theirs to see nor a fact about their preparation.

### A bug the first live response exposed

The default window came back as **11–17 November** when it was the 18th. The window was
computed from `datetime.now(timezone.utc).date()`, and at half past midnight in India that
is still yesterday in UTC. "What did I miss yesterday" has to mean the student's
yesterday, so the endpoint now takes an IANA zone the way the flashcard queue already
does, and the frontend sends the device's own. Confirmed against the running server:

    UTC            -> 2026-11-11 .. 2026-11-17
    Asia/Calcutta  -> 2026-11-12 .. 2026-11-18

An invented zone is refused with 422 rather than quietly falling back, because silently
answering about the wrong days is the failure being prevented.

### And the silent button from §4, fixed

The console named the mechanism: `An invalid form control with name='source' is not
focusable`. The source `<select>` was `required` and sat inside a collapsed `<details>`.
Native constraint validation runs *before* the submit event, so the browser blocked the
submission, then could not focus the control to explain why — and nothing reached the
student.

Worth recording that my first attempt at this did not work: I added an explicit check in
`onSubmit`, which never ran, for exactly the same reason. The fix is to drop `required`
from that select so the submit event fires and the handler can report it:

> Choose a lecture or topic to make the cards from.

## What I did not build

Listed rather than quietly skipped.

- **Per-student view tracking.** The foundation for "what have I not read" and for an
  honest catch-up view. A new table plus a migration, so it needs approval before running,
  and I did not want to leave a half-applied schema change behind.
- **A cross-course revision sheet.** This one is per course. A student sitting JEE revises
  physics, chemistry and mathematics together, and the same consolidation across courses is
  a natural extension of the same service.
- **Auditing the rest of the application for the same silent-validation pattern.** It is fixed where it was found; `required` on a control inside a collapsed section fails the same way anywhere it occurs.
- **Syllabus topics for the new unit.** `Exam Preparation` still says "Add topics to this
  course syllabus to start a practice set", so practice generation remains untested against
  this content.

## Verification

- **390 passed, 9 skipped.** New: `tests/test_revision.py` (14),
  `tests/test_catchup.py` (21), `tests/test_dashboard_honesty.py` (3), plus flashcard and
  note-schema regressions in `tests/test_lecture_voice.py`.
- Frontend typechecks clean and builds.
- Walked in the browser as the student: home screen → course → library (4 notes, formulas
  typeset, diagrams drawn) → flashcards (14 generated) → revision sheet (23 formulas
  rendered via KaTeX, 57 source attributions, teaching order correct) → catch up (a
  three-day window finds the one lecture taught in it; two weeks finds all four in
  teaching order; a window with nothing in it says so rather than rendering blank).
