# The first pilot

One teacher, one course, four weeks, one number. Everything here is sized so that
a failure costs a month and about ₹2,000, and a success is something you can show
a second college without arguing.

## What the pilot is testing

Not whether the software works — 1,070 tests say the code does what it was told
to. The pilot tests the two assumptions the whole product rests on, neither of
which has ever been put in front of a person who did not build it:

1. **A teacher will press record every class**, week after week, without being
   chased.
2. **A student will revise from these notes** instead of a friend's photo of the
   board.

If either is false, no feature fixes it. Find out in four weeks, not four months.

## The one number

**Of the students in the class, how many opened the notes within 48 hours of the
lecture?**

Measure it per class, not in total, so you can see it fall. Everything else —
practice attempts, tutor questions, flashcards — is secondary, and watching all
of it at once is how a pilot ends with no answer.

| After four weeks | What it means | What you do |
| --- | --- | --- |
| Over 60% | The notes are the product | Go to three teachers, one department |
| 30–60% | Something real, something wrong | Interview the non-openers before building anything |
| Under 30% | They are not revising from this | Stop. Change the product or the buyer |

Decide these thresholds now, before you have feelings about the teacher.

## Before day one

Nothing below is optional, and all of it is on you, not the college.

- [ ] **Pay for the AI.** Gemini and Groq are both on free tiers today — 20 and
      100 requests a day — and one real teaching day exhausts them. Budget
      roughly ₹1,500–2,000/month for the pilot. Until this is done, the pilot
      cannot start.
- [ ] **Deploy the API.** It runs on your laptop today. A teacher cannot depend
      on your machine being awake. `DEPLOYMENT.md` has the Render path.
- [ ] **Decide where the worker runs.** The transcription and embedding half
      needs 3.4 GB of models and cannot go on a free instance (see
      `LOCAL_WORKER_GUIDE.md`). For one college, one machine you control, left
      on, is an acceptable answer — but it has to be a machine, not a laptop you
      carry to meetings.
- [ ] **Run one full lecture through it yourself.** Record 50 minutes of
      anything, end to end, and time it. You have never done this. Until you
      have, you do not know what you are promising.
- [ ] **Write the consent notice into the college's own words.** The product
      already blocks recording until the teacher confirms the class was told.
      Get that sentence approved by whoever at the college owns student data,
      in writing, before the first recording. This is the thing that can end a
      pilot on day three.
- [ ] **Agree what happens to the audio.** Simplest defensible answer: the audio
      is deleted once the transcript exists, and the college can ask for
      everything to be deleted at any time. Say it out loud to the teacher.

## Choosing the teacher

The pilot is a bet on one person, so pick for the person, not the subject.

**Pick someone who:** teaches the same class at least twice a week; has students
who actually need notes (a theory-heavy course, not a lab); has complained out
loud about repeating themselves; and will tell you something is bad to your face.

**Avoid:** the head of department (too busy, too polite), the most tech-excited
person in the building (they will like it regardless), and anyone teaching a
final-year course where students are already checked out.

One course. Not two. Not "a couple of teachers who were interested."

## The four weeks

**Week 0 — sit in the room.** Attend one class without the product. Watch what
students actually write down and what they photograph. You are looking for the
moment the notes would have helped; if you cannot find it, you have the wrong
class.

**Week 1 — you run it.** You are in the room, you press record, you watch the
notes generate, and you walk the teacher through approving them. Fix what breaks
that evening. Do not add anything.

**Week 2 — they run it, you are there.** The teacher presses record. You say
nothing unless asked. Note every moment they hesitate — each one is a design
flaw, not a training gap.

**Week 3 — they run it, you are not there.** This is the real test. If recording
stops happening this week, that is the finding, and it is more valuable than any
feature.

**Week 4 — the students.** Sit with five students who opened the notes and three
who did not. Ask the non-openers what they used instead. Do not demo anything;
you are there to listen.

## What you ask the college for

Keep it small enough to be a yes from one person:

- One course, one teacher, four weeks.
- Written permission to record that class, with the consent notice read to
  students in the first session.
- A named person who owns student data, to approve it.
- Nothing else. No contract, no money, no IT integration, no student accounts
  beyond that one class.

Offer in return: the notes are theirs, you delete everything on request, and you
will show them what the class understood at the end.

## What will probably go wrong

| Risk | What it looks like | What you do about it now |
| --- | --- | --- |
| The teacher forgets to record | Week 3 has two classes, not four | A phone reminder 10 minutes before class — not a feature, a habit |
| Classroom audio is bad | Transcripts full of nonsense | Test the actual room in week 0; a ₹1,500 lapel mic fixes most of it |
| The AI runs out mid-term | "Try again in a few minutes" during a demo | Paid tier, and `scripts.prototype check` before anything you present |
| Students never find the notes | The number is 12% | That is the finding. Do not paper over it with notifications |
| The teacher edits every note heavily | Approval takes 20 minutes | Good signal, bad product — measure the edit time from week 1 |

## What the pilot costs

| | |
| --- | --- |
| AI for one teacher, 40 students, a month | ~₹150 (measured — see `docs/costing/what-it-costs.html`) |
| Paid-tier headroom while you rehearse | ~₹1,500 |
| Hosting (Render + the worker machine) | ~₹0–2,000 depending on the worker |
| Your time | Three classes attended, one evening a week |

The AI is not the expense. Your attention is.

## What this pilot deliberately does not do

No billing. No self-serve signup. No second college. No mobile app. No new
features during the four weeks — if you build while piloting, you will not know
which thing moved the number.
