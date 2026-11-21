# Delivery oversight

Written from the point of view of the person accountable for teaching — a head of
department — and then built. The requirements below are the reasoning, not a summary of
the code.

## What I need, and why

My accountability is narrow and specific: **the syllabus gets taught, and it reaches
students.** Everything on this screen serves that, and the things that do not serve it are
left out on purpose.

Three signals exist for every course, whatever else is configured:

| Signal | Why I need it |
| --- | --- |
| **Lectures delivered**, and when the last one was | The base fact. Without it nothing else means anything. |
| **Published against delivered** | The most actionable number in the system. A lecture taught with notes unapproved means the class happened and *the students cannot revise it*. |
| **Silence** | A course that has gone quiet. Judged against its own rhythm, not a flat threshold. |

Two more exist only where the data does, and are reported as absent rather than as zero:

| Signal | Precondition |
| --- | --- |
| **Syllabus coverage against the term calendar** | A syllabus with mapped topics *and* a term with dates. This is the only honest measure of "behind", because it is the only one with a plan to be behind. |
| **Cohort understanding** | A cohort above the minimum size. Stays in `institution_academic_service`, where that rule already lives. |

## What I refuse to have

These are the decisions I would defend hardest, because each is a thing the screen could
easily have done and would have been worse for doing.

### No teacher scores, and no league table

A number attached to a colleague's name, computed from partial data, is a management
artefact rather than a measurement. Worse, it changes incentives in the wrong direction:
the rational response to being scored on recorded activity is to record less, not to teach
better. Courses are ranked by how much attention they need. Teachers are named because
someone has to be spoken to — not scored.

`tests/test_delivery_health.py` greps the whole response for `score`, `rating`, `league`,
`percentile`, so this cannot drift back in unnoticed.

### No invented schedule

A course with no syllabus is labelled **not measurable**, never "35% behind". Nothing says
what should have been taught by now, so there is nothing to be behind. Writing a percentage
there would be fabrication with a percent sign on it.

The dashboard also reports **how many courses can be judged against a plan at all**. On the
demo institution that is `0/2`, and it is shown rather than hidden: if most of my courses
cannot be measured, that is a finding about the institution — probably about syllabus
uploads — and I should be looking at it instead of at a reassuring average.

### Nothing about individual students

Delivery is about teaching. Enrolment counts appear, so I can see how many students a
problem affects, and they are never joined to anything about an individual's work. What
students demonstrated stays aggregate-only, behind the existing minimum cohort.

This boundary is not reluctance. It is what makes the tool usable: staff cooperate with a
system that measures delivery and would quite reasonably resist one that watches people.

## Judgement calls in the measurement

### Silence is judged per course

A flat "no lecture in 14 days" threshold libels a fortnightly course for behaving
fortnightly. So each course's **own median gap** is computed from its history and silence
is measured against that — `> max(normal × 2.5, 10)` days.

The median rather than the mean, because one three-week holiday in the middle of a term
should not redefine a weekly course as fortnightly and suppress a real gap later. Three
lectures minimum before any rhythm is claimed; below that, there is no pattern, only two
points, and silence is reported as *merely a gap* with the reason given.

Live example from the demo: Chemistry, last lecture 10 days ago, normal gap 7 days. **Not
flagged** — 10 is under the 17.5-day bar for that course. That restraint is the feature.

### Thresholds, and why they are where they are

- **Backlog ≥ 3 is attention, 1–2 is watch.** One lecture awaiting notes is ordinary and
  self-resolving. A standing queue of three means students are revising from nothing.
- **Schedule slack 20%.** Coverage naturally lags elapsed time — a term's last weeks go to
  revision, not new material — so the bar is generous, and only ever applied where a real
  syllabus and real term dates both exist.
- **A course with no lectures gets one flag, not five.** Every other delivery signal is
  meaningless before the first lecture, and a wall of findings would bury the only one that
  matters.

### Ranking is stable

Worst standing first, then count of attention flags, then backlog, then silence, with ties
broken by name. The name tiebreak exists so a course does not change places between
refreshes — a head of department has to be able to trust a course's position in the list.

## The notify button

Clicking **Raise with [teacher]** writes a `delivery_nudges` row carrying:

- the finding **in the dashboard's own words at that moment**, so the record still reads
  sensibly after the problem is fixed and the numbers move — otherwise an old concern looks
  unfounded;
- anything the sender typed, kept visually distinct from the generated finding;
- who raised it, who it is for, and the sender's own calendar day.

One per course, per reason, per person, per day. That constraint exists to make a
double-clicked button harmless, **not** to rate-limit chasing: raising the same concern
again next week is legitimate and is recorded as a separate row.

### Its own table, deliberately

A staff nudge is not a `student_notifications` row, for three reasons that each matter
independently: that table's delivery is filtered by *student* notification preferences, a
DB CHECK constrains its `kind` to six student event types, and a dismissible notification
cannot serve as an audit trail. Widening that CHECK would have put two unrelated things in
one table and made its preference filtering meaningless for half its rows.

The new table's CHECK is written into the migration as well as the model — the lesson from
the membership-role defect earlier in this project, where a CHECK that disagreed with the
ORM was invisible to tests built from ORM metadata and failed only against real
PostgreSQL.

### Authorised by visibility, not by a second permission

This looks lax at first glance and is not. Permissions here come from the membership role,
while a scoped assignment decides what data a person can *see* — so a department head is a
`member` whose scope is their department. Requiring an owner-level permission to raise a
concern would lock out precisely the people the screen exists for.

So the endpoint re-resolves the caller's visible courses and refuses anything outside them.
A member with no oversight assignment sees no courses and can therefore raise nothing.
Verified live: raising a concern about a course in another institution returns **404**, not
403 — a course elsewhere should not be distinguishable from one that does not exist.

I originally wrote `institution.manage`, which does not exist in this codebase's
vocabulary. It failed with a 403 the first time I used my own button.

### The teacher can read it

This is the half that makes it a conversation rather than surveillance, and it is not
optional. `GET /delivery/concerns` returns everything raised about the courses someone
teaches — the same words, not a summary — with the sender named. Only the teacher
concerned can acknowledge; an administrator marking their own nudge as seen would make the
field meaningless, and the API returns 403 if they try.

Verified end to end: the faculty account sees *"Notes not published · Demo Chemistry · 3
lectures taught but not published… Could you approve these before the weekend? The batch
has a test on Monday. Raised by Demo Academy Director on 2026-11-18."*

An acknowledged concern recedes but is never hidden. The record outlives the notification.

## The charts

Both are hand-drawn SVG: two forms, tiny data, and a charting library would cost more in
bundle size than it saves in code.

**Lectures taught and published, by week.** Two lines, one axis. This answers what no total
can — whether publishing keeps pace with teaching. A widening gap between the lines *is*
the finding; neither line alone shows it. The current week is marked partial, so a Monday
reading does not look like teaching has collapsed.

**Coverage against term elapsed.** The bar is what was covered; a tick marks where the
calendar is. Courses missing a syllabus or term dates are named in a sentence below rather
than drawn at zero, which would read as failure instead of absence.

Colour was decided last and computed rather than eyeballed. The two series hues are
categorical slots 1 and 2, validated with the palette checker: worst adjacent
colour-vision-deficiency ΔE **24.7 light / 26.8 dark** against a floor of 8, both clearing
3:1 contrast on their own surface. Dark mode is a separate set of steps chosen for the dark
surface, not an automatic inversion.

Rules the charts hold to, each because the alternative is a known failure:

- **Never two y-scales on one plot.** The alignment between them is arbitrary, so the chart
  invents a correlation the data does not contain.
- **Colour follows the entity, not its rank.** Taught is always slot 1 whatever the values
  do; a reader who learned which line is which is not re-taught on refresh.
- **Identity is never colour alone.** Two series means a legend *and* direct labels.
  Severity gets a glyph and a word as well as a colour; standing shows as a left edge *and*
  a labelled chip.
- **Status colour means status.** The reserved good/warning/critical palette is never used
  for a series, and never carries meaning without a word beside it.

## Verification

- **422 passed, 9 skipped.** 32 new in `tests/test_delivery_health.py`, weighted toward
  what the feature refuses to claim rather than its arithmetic.
- Migration `l8ef0db51279` applied: one new table, **every existing row count unchanged**
  (courses 11, lectures 15, notes 15, users 38, institutions 3), 39 tables → 40.
- Driven as the director in the browser: the dashboard renders, the timeline hover shows
  *"Week of Oct 26 · 1 taught · 0 published"*, the raise button correctly reads **"Raised:
  Notes not published"** and is disabled after sending.
- Driven as the faculty member: they see the concern, acknowledge it, and the HOD's attempt
  to acknowledge on their behalf returns 403.
- The nav shows **Teaching → Delivery** for staff and not for students.

A note on one false alarm: the timeline hover appeared broken under test. It was not — the
browser pane viewport was 404×262 and the chart sat at y=671, so nothing was hit-testable.
It works at any real size. Worth recording because the first instinct was to go looking for
a bug in the handler.

## Seeding

`scripts/seed_delivery_demo.py` adds one chemistry course in the state a real one drifts
into: five lectures, two published, three awaiting approval, and then a gap. Without a
course that has something wrong with it there is no way to exercise the finding, its
wording, or the notify button.

Everything it creates is *teaching* state — courses, lectures, notes with a status. No
student answer, score, mastery row or attendance record is fabricated, because those would
be claims about people rather than about material.

## Not built

- **Cohort understanding on this screen.** It exists in `academic_overview` with the
  minimum-cohort rule; joining it here would be a presentation change, and I would want to
  think carefully about placing learning outcomes beside delivery metrics on a page that
  names teachers.
- **Email or push for a raised concern.** It currently appears when the teacher next opens
  the page. Reaching them where they are is a separate piece with its own consent
  questions.
- **Trend over terms.** The timeline covers twelve weeks. "Is this course always like
  this" is a different and more sensitive question than "what is happening now".
