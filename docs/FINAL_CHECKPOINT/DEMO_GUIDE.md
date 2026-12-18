# Demonstration guide

> Superseded by [Presenting Audaxity](../demo/PRESENTING.md), which starts with one
> double-click and uses the current screens. Kept for its history.

A rehearsed order of actions with the result you should see at each step. Read
[Known limitations](KNOWN_LIMITATIONS.md) before presenting — two of them affect what you
should and should not click.

Setup is in [Local setup and run](LOCAL_SETUP_AND_RUN.md). All demo accounts use
`MinutesDemo!2026`.

## Before you start

Run both servers, run the seed, and run the smoke test once. If it reports 29 passed you
are ready; if not, stop and fix it rather than discovering it live.

Two things to keep in mind while presenting:

* **The institutional views have no screens yet.** Show them through
  `http://127.0.0.1:8000/docs`, not by clicking. Say so plainly; it reads as honesty, and
  a prospective customer can tell the difference between "API first" and "not built".
* **Seeded courses have no lectures or assessments.** They will show empty states, and
  those empty states are the point — see §4.

## 1. The product in one sentence

> Minutes connects what is taught, what is learned, and what needs attention.

Everything below is that sentence in three acts.

## 2. One platform, three kinds of institution (2 minutes)

Open `http://127.0.0.1:8000/docs` and call
`GET /api/v1/institutions` as each owner, or simply show the seed output.

| Institution | Hierarchy on screen |
| --- | --- |
| Demo Public School | Campus → Grade 10 → Section B → Mathematics |
| Demo Competitive Academy | Campus → JEE Advanced 2027 → Weekend Batch A → Physics |
| Demo State College | Campus → Computer Science → 2026-27 → Semester 4 → Section A → Database Systems |

**The point to make:** the same tables, the same engine. A school is not asked to create
departments; a coaching institute is not forced into semesters. The terminology travels
with the segment.

## 3. The institution's academic view (3 minutes)

Sign in as `principal@demo-school.example`, take the token, and call:

```
GET /api/v1/institutions/{institution_id}/academics/overview
```

Point at three things in the response:

1. `structure` — campuses, departments, groups, courses, and how many courses are
   actually placed in a group.
2. `teaching` — lectures delivered and notes published. **Was it taught.**
3. `mastery` — what students demonstrated. **Did they understand it.** Separate block,
   never derived from the first.

Then say the thing worth saying: `"has_evidence": false` and
`"note": "Not enough assessment data yet."` The product refuses to invent a number. Most
dashboards would have drawn a 0% bar here.

## 4. The student journey (5 minutes — the strongest part)

Sign in at `http://localhost:5173/login` as `student1@demo-school.example`.

**Home** (`/workspace`) shows the dashboard in one request. Every section is an honest
empty state:

> "Nothing measured yet — Answer some practice questions and this will start describing
> what you understand. Until then nothing is claimed either way — which is not the same
> as a score of zero."

> "Nothing is reading as weak — Only topics you have actually answered questions on can
> appear here."

**This is the demonstration.** A topic that was taught is not a topic that was understood,
and a topic nobody has assessed is not a weak topic. Most products would show a progress
ring at 0%.

**My courses** (`/workspace/courses`) shows exactly the enrolled course.

**Notes library** (`/workspace/notes`) searches across every enrolled course. Nothing
unapproved can appear, enforced in SQL.

**Profile** (`/workspace/profile`) shows the academic context in that student's own
words — "Grade 10 · Section B · Term 2" for the school student, "Year 2 · Section A ·
Semester 4" for the college student. Same columns, different labels.

## 5. The full academic loop (on a real course)

The seeded courses have no material. To show the loop end to end, use a course that
already has lectures and a confirmed syllabus — the existing `dsa` course has 10 lectures,
a 62-topic syllabus and 259 alignment mappings.

1. Teacher opens the course and adds a lecture or transcript.
2. Minutes transcribes, generates notes, aligns them to the syllabus.
3. The syllabus view shows coverage per topic **with the transcript evidence**, and
   distinguishes covered, partly covered, mentioned and not covered.
4. The teacher approves the notes.
5. The student sees the approved notes, asks the AI tutor a grounded question, and
   practises.
6. Mastery appears — with its confidence and the evidence count behind it.

Requires AI credentials. Rehearse it once before presenting.

## 6. Privacy and isolation (2 minutes)

Worth showing explicitly; institutions ask about it immediately.

Sign in as `registrar@demo-college.example` and call the school's overview:

```
GET /api/v1/institutions/{school_institution_id}/academics/overview
```

**403.** A different institution's owner cannot read it, even naming the id directly.

Then make the three statements that matter:

* Administrators and teachers have **no route** to a student's AI conversations,
  bookmarks, flashcards or study plans.
* Cohort figures are withheld below **five** assessed students, with the sample size
  always shown.
* A student route never takes a student identifier, so no URL can be edited to read
  someone else's work.

## 7. If something goes wrong

Re-run `scripts/smoke_demo.py`. It names the broken journey in one line, which is faster
than debugging live. If an AI feature fails, say that its provider is unavailable — the
application reports that honestly rather than inventing an answer, which is itself worth
pointing out.
