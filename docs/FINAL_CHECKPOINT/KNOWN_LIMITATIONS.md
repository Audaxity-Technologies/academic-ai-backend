# Known limitations

An honest list of what is incomplete, externally dependent or unverified, so nothing is
discovered for the first time in front of a prospective customer.

## 1. Must be disclosed during a demonstration

**The teacher pipeline needs AI credentials and was not re-run in this checkpoint.**
Lecture upload, transcription, note generation and syllabus alignment are pre-existing and
unmodified, and the live database holds 10 lectures, 10 notes and 259 syllabus mappings
from earlier real runs. But the audio-to-approved-notes journey was not executed again
here, and it cannot run at all without a configured provider. Demonstrate it on a course
that already has material, or configure a provider first and rehearse it once.

**Seeded courses have no lectures, syllabus or assessments.** The seed creates the
institutional structure, courses, teachers and students. It does not fabricate lectures,
notes or student answers, because synthetic assessment data presented as student
performance would be a lie. Every seeded course therefore shows honest empty states, and
the institutional overview correctly reports "Not enough assessment data yet." To show
the full loop, use a real course with real material.

**Institutional screens are API-only.** The institution overview, course linkage and
academic hierarchy are complete and tested on the backend, and have **no frontend
screens**. They can be demonstrated through `/docs` or `curl`, not by clicking. The
student and teacher experiences are the ones that demo visually.

## 2. Not implemented

* **Student experience Phases 4, 6, 7 and 8**: PYQ mapping review and paper attempts,
  study-planner exam schedules and adaptive rescheduling, mock tests as a concept distinct
  from personal practice, the AI viva, and accuracy-over-time reporting. See
  [the student report](../../STUDENT_EXPERIENCE_IMPLEMENTATION_REPORT.md) §5.
* **Image-based flashcards.** The notes pipeline stores no images, so there is nothing to
  make a card from.
* **A lecture detail page.** Lectures are read inside the course workspace; lecture links
  point there.
* **Institutional invitations and onboarding.** Members are created by the seed or
  directly. There is no invite flow.
* **Billing, attendance, timetabling, admissions, HR, SSO, mobile apps.** Deliberately out
  of scope.

## 3. Verified only partially

**Concurrency on the single-current-academic-year rule.** The partial unique index exists
in the migration and the service unsets the previous year in the same transaction, but no
concurrent-request test was run. Behaviour under simultaneous writes is reasoned about,
not demonstrated.

**RAG isolation across institutions.** Retrieval is scoped by course, which is the correct
boundary, and that scoping was not weakened. It has not been exercised with two
institutions holding courses of similar content.

**Scale.** Every figure in these reports comes from a database holding tens of rows.
Nothing has been profiled against an institution's real volume. The institution overview
in particular issues several queries per request and has not been load-tested.

## 4. Design decisions that may look like gaps

**Academic years and terms are not scope-filtered.** They carry no campus, department or
group — they are the institution's calendar. Withholding them from a member would conceal
reference data rather than protect anything. Recorded in
[the security report](SECURITY_AND_PERMISSION_REPORT.md) §3.

**Short and long answers are never scored.** There is no marking scheme, and a model's
opinion of a paragraph is not a grade. Students compare against a model answer and rate
their own understanding; those questions contribute nothing to mastery.

**Cohort aggregates are withheld below five assessed students.** An average over four is
four students' records wearing an average's clothes.

**Teaching coverage and student mastery are never combined.** They answer different
questions and are reported as separate blocks everywhere, by design.

## 5. Operational notes

* The frontend's API base URL is **fixed to `http://127.0.0.1:8000`** in
  `app/lib/api/client.ts`. Running the backend on another port breaks the frontend.
* Demo accounts share one password, documented as local development credentials. They
  must be changed before any deployment.
* The `.env` file holds real credentials and is not in source control. `.env.example`
  lists what is needed.
* Migration `h4ae6f71d835`'s downgrade will fail if any `member` membership exists. That
  is correct — those rows must be resolved deliberately — but it means the downgrade is
  not automatic once the institutional features are in use.
