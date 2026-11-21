# Interface pass: student and teacher screens

This is the second half of the institution-head brief — "use appropriate frontend
skills and enhance the students and teachers experience in using the site". It is a
refinement of an interface that already has an identity, not a redesign.

## What was deliberately not touched

The palette and the typefaces. Minutes already has a visual language — navy `#013057`
as ink and active state, `#526578` as secondary, `#bdc4cc` for rules, a warm cream
`#e7e3dd` page — and every change below is made inside it. A new palette would have
been the most visible kind of work and the least useful: nothing in the brief asked
for a different-looking product, and a half-converted colour scheme is worse than
either one on its own.

The axes actually left free were **structure** and **language**, so that is where the
effort went.

## 1. Twelve tabs became four modes

The course screen listed twelve destinations in one flat row. It overflowed its own
container — "Resource Library" was cut off at 1280px — but the overflow was the
symptom. The real fault was that the row was ordered by the system's feature
inventory, and a student recognises none of those categories.

They are now grouped by what the student is doing:

| Mode | Screens |
| --- | --- |
| **Study** | Lecture notes · Ask a question · Syllabus · Reading and links |
| **Revise** | Revision sheet · Catch up · Flashcards |
| **Practise** | Practice questions · Past papers |
| **Track** | Understanding · Progress · Study planner |

Four, then two to four. Twelve destinations are still twelve, but nobody scans twelve
at once any more, and each mode carries a line saying what it is for.

The open mode is **derived from the open tab**, not stored beside it. That is what
makes a deep link work: `?tab=progress` from a notification lands on Track → Progress
with no extra state and no chance of the two disagreeing.

### The two tiers are different forms on purpose

A row of twelve look-alike buttons was the problem; two rows of look-alike buttons
would have been the same problem stacked. Tier one keeps the application's existing
active-tab language — navy text on a navy underline — at a larger size. Tier two is a
**segmented track**: one recessed object with a part raised, not a row of independent
chips.

That second decision was a correction. Tier two was first built as round navy-filled
pills, which is precisely how several panels below already render their *in-page*
filters — the revision sheet's "Everything / Formula sheet / Where marks go" row among
them. Navigation between screens and filtering within one screen looked identical.
A segmented track with a square-ish radius cannot be confused with those.

The track colour was also a correction: the first one was a cool grey that vanished
against a warm cream page. Warm `#d8d3ca` was the fix. Both faults were invisible in
the code and obvious on screen.

### The labels are not first-person any more

They started as "What I understand", "What I have covered", "Catch up on a missed
class". A teacher browsing their own course gets these same screens — existing
behaviour, not something introduced here — so half the people reading those labels
were being addressed as someone they are not. They now use the words the application's
own left navigation already uses: Understanding, Progress, Catch up.

## 2. Empty states say what to do, not what is absent

Eleven of fourteen empty states named an absence: "Nothing saved yet", "No material
yet", "Nothing measured yet", "None yet", "Not set". Three offered a way forward.

Every title now names the thing that belongs there or the action that creates it, and
four gained a destination:

| Was | Now |
| --- | --- |
| Nothing saved yet | Save anything you want to come back to · *Browse the notes library* |
| Nothing planned for today | Plan a day and it shows up here · *Open the study planner* |
| No material yet | Approved notes land here first |
| Nothing measured yet | Answer a few questions to start this · *Try a practice set* |
| No dates entered | Add an exam date to see the time left · *Add a date* |
| Nothing is reading as weak | Nothing is looking weak so far |
| No notes yet | Your notes appear here as they are approved |
| Nothing yet (notifications) | We will tell you when something happens |
| Not set (profile) | Tell Minutes where you study |

"Nothing is reading as weak" is worth singling out: it was never an absence at all, it
was good news reported as a void. The bodies were mostly already doing their job and
were left alone.

One of these rewrites introduced a bug, recorded below.

## 3. Three defects found by looking at the running application

None of these were visible in the code.

### The charts were the only thing in the app honouring the OS dark preference

`delivery.css` carried an `@media (prefers-color-scheme: dark)` block. Nothing else in
the frontend does; this application's theme signal is the `.dark` class that `app.css`
declares as its Tailwind dark variant, and nothing sets it. So on any machine set to
dark at the OS level, those two chart cards went dark against a light page —
unreadable heading, near-invisible empty-state sentence.

Rekeyed onto `.dark`. The dark steps themselves stay: they are validated against the
dark surface and will be right whenever the application gains a dark mode. They just
no longer fire on their own. **A component may not opt into a theme the application
has not adopted.**

### A teacher with no oversight scope was shown a dashboard of zeros

The delivery route handled "not a member of any institution". It did not handle the
much commoner case: a member who holds no oversight assignment. They reached the page
from the Teaching link and got stat tiles reading 0, flat charts, and —
worst — **"measurable against a plan: 0/0, all courses have a syllabus and term"**, a
confident claim about an empty set.

No courses in scope is not a reading of zero and must not be drawn as one. It now says
so in a sentence, and the concerns raised about courses they *teach* still appear
above it, because that half is the point.

### The page the Teaching link opens had no navigation

`/institution/delivery` rendered a bare `<main>`. A teacher clicking **Teaching →
Delivery** in the left navigation arrived somewhere with no left navigation, no
breadcrumb and no way back to their courses. It is now inside `StudentShell` like
every other destination in that menu, and the dashboard's own `<h1>` was demoted so
the page has one heading rather than two.

### And one I caused

Retitling the dashboard's no-courses state to "Your coaching centre adds you to
courses" was right for a student and absurd for the head of department, who sees the
same page. It is now branched on role: staff are told this is the student view, that
their account is not enrolled in anything, and where their teaching actually lives.

The lesson is the same one as `institution.manage` and the `prefers-color-scheme`
block: writing against an assumed convention rather than the one the codebase uses, or
against an assumed reader rather than everyone who arrives.

## Verification

- **422 passed, 9 skipped** — unchanged; this pass touched no backend code.
- Frontend typechecks; production build succeeds (377.49 kB server bundle).
- Driven as the student: the four modes, the segmented track, and `?tab=progress`
  landing on Track → Progress.
- Driven as the faculty member: their raised concern, the honest empty dashboard, and
  the Teaching link now landing inside the shell with Delivery marked current.
- Driven as the director: the full dashboard inside the narrower shell column, with
  the timeline crosshair still reading *"Week of Oct 26 · 1 taught · 0 published"*.
- Checked at 375×812: the modes row scrolls horizontally, the segmented track wraps
  within its own container and still reads as one object.

A note on method, since it cost time twice. A synthetic `mouseover` dispatched through
the browser's JavaScript tool reported the chart hover as broken, both before and
after this pass. It is not broken. Chart interaction gets tested with a real pointer at
a real viewport size, or not at all.

## Not done

- **The course screen still has no sense of where you are in the term.** The modes
  answer "what am I doing"; nothing answers "how much of this is left".
- **Cross-course revision.** A JEE student revises physics, chemistry and maths
  together; both new screens are still per course.
- **Staff land on the student dashboard.** Branching the copy is a patch over it. A
  teacher's home page should probably be their teaching, not an enrolment they do not
  have.
- **The rest of the application has not been audited for the two patterns found
  here** — a component theming itself independently, and an empty state that reports
  an empty scope as a measurement of zero.
