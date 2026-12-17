# Product audit: student, teacher, institution

17 December 2026. Written for the founder.

How it was done: every page was opened in the running app as a seeded demo student, a
teacher, and an institution owner (Demo Competitive Academy), and the code behind each
problem was read. No real users were interviewed, so "confusing" below is a judgement;
"broken" is something that was seen to happen.

## The short version

The parts are good and the joins are weak. Each person's work arrives at another
person's screen late, in the wrong place, or not at all:

- A teacher announces a test on Thursday. The student's home page says "Add an exam
  date to see the time left."
- Five sets of notes wait for the teacher's approval. The dashboard counts them, but
  the number is not a link, and the course's own Notes tab cannot approve them.
- The institution sees "3 lectures not published" and cannot see what any lecture was.

Nothing on this list needs a new feature. It needs the existing ones connected.

## As a student

| # | Problem | Kind |
|---|---------|------|
| S1 | Any moment the server is unreachable signs you out, because the sign-in check treats every error as "not signed in". On the free hosting plan, where the server sleeps, this would happen to everyone, daily. | Broken |
| S2 | Tests and reminders from the teacher never reach the home page. "Upcoming" shows only what the student typed in. | Broken join |
| S3 | "14 flashcards due → Review cards" opens the Understanding page, which has no flashcards. | Broken |
| S4 | The unread count is inflated by old "New lecture" notices that repeat "Notes published" for the same lecture. The code no longer creates these pairs; the rows already stored remain. | Noise |
| S5 | All 13 course screens repeat the announcements and the large course banner, so the thing you clicked starts below the fold. | UX |
| S6 | Topics called "Content" appear eight times in the flashcard filter and the practice picker, from the syllabus bug fixed earlier today. Syllabuses confirmed before the fix are still broken. | Broken data |
| S7 | "Understanding" and "Progress" sit side by side and answer the same question with different words (strong/proficient/developing against mastered/developing/struggling). | Redundant |
| S8 | One feature has three names: "Practise", "Practice questions", "Exam Preparation Studio". | UX |

## As a teacher

| # | Problem | Kind |
|---|---------|------|
| T1 | Approving notes is the most repeated job and the hardest to reach: not linked from the dashboard, not possible in the course's Notes tab, only in a second version of the course under "Notes and students". | Broken join |
| T2 | A concern raised by the institution is not in "Waiting on you". It sits on its own page with no count. | Broken join |
| T3 | The Classes tab says "No classes yet" for a course with six recorded lectures, because it only knows planned classes. | Misleading |
| T4 | Recordings uploaded without a title show as `8b162721e0e7442a…_lecture`. | Polish |
| T5 | An Operating Systems syllabus was accepted for a Physics course without a word. Coverage went to 0% and the institution was told the course is 96% behind. | Missing guard |
| T6 | Each course exists twice, at `/teach/courses/…` and `/workspace/courses/…`, with different tabs. | Structural |

## As an institution

| # | Problem | Kind |
|---|---------|------|
| I1 | It can see that teaching happens, never what was taught. No lecture titles, dates or notes anywhere. | Missing |
| I2 | The alarms are honest but only appear if someone opens the page. Nothing is sent. | Missing |
| I3 | "How students are doing" is empty until students answer enough questions, and gives no hint about what would fill it. | Weak |
| I4 | The Features page said teachers upload past papers. Students upload their own, privately. | Wrong copy |

## Features that do not earn their place yet

- **Reading and links** is a generic search of Crossref and OpenAlex. It knows nothing
  about the course, and a school student will not use it.
- **Progress** (the student course tab) duplicates Understanding. Merge them.
- **Flashcard decks and four filters** on a deck of 14 cards. The queue is the feature;
  the filters should appear when there are enough cards to need them.

These are recommendations. Removing features is the founder's decision, so none was removed.

## What was fixed

Checked by 954 backend tests (15 of them new, in `tests/test_role_handoffs.py`), 27
frontend tests, and by opening the changed screens as each role, unless noted.

| # | Now |
|---|-----|
| S1 | Losing the server keeps you signed in. The page says it is connecting and opens by itself when the server answers. Checked by stopping and restarting the API. |
| S2 | Home shows what teachers announced, and dated tests and deadlines appear under Upcoming. |
| S3 | "Review cards" opens the flashcards, in the course with the most due. Suggestions for a feature the institution turned off are no longer made. |
| S5 | Announcements and the large banner stay on the course's opening screen. Elsewhere the banner is one line. |
| S6 | A confirmed syllabus whose modules were never split offers "Split them into topics". It makes a new draft to review; the confirmed version stays until the teacher confirms the draft. On the stored Operating Systems syllabus a dry run gives 65 topics and subtopics in place of 8. **Not applied to it: that is the teacher's decision.** |
| S8 | The screens are called what their tabs are called: "Practice questions" and "Reading and links". |
| T1 | Drafts are first under "Waiting on you", the counts are links, and the Notes tab publishes. The publish request was checked in the browser but stopped before it reached the server, so no demo note was published. |
| T2 | Unseen concerns appear under "Waiting on you". No demo concern existed, so this one was not seen on screen. |
| T3 | The empty Classes tab says where recorded lectures are. |
| T5 | A syllabus that looks like another subject's is flagged before it is confirmed. It warns and does not refuse. |
| I1 | Each course has "See what was taught": every lecture with its date, state, summary and syllabus topics, and published notes in full. Drafts are listed but cannot be read. Students and people who do not oversee the course get "not found". |
| I4 | Corrected. |
| Flashcards | Filters are folded away and empty stages are hidden. |
| Lost transcripts | When a recording gave no usable notes, its transcript was thrown away. It is now kept, and a failed lecture on the teacher's home offers "Record again" beside "Try again". The button was not seen on screen. |

## Still open, in the order I would do them

1. **Send the institution's alarms (I2).** A weekly message to the director: which courses
   slipped, and why. This is what makes the institution side worth paying for.
2. **One home per course for teachers (T6).** Move enrolment into `/teach` and retire the
   second version.
3. **Merge Understanding and Progress (S7)**, with one set of words.
4. **Say what would fill the Students page (I3).**
5. **Notes jobs across restarts.** When notes are made by a separate worker, restarting the
   API can mark a lecture as failed while it is still being worked on. Fix before
   deploying with a worker.
6. **Decide on "Reading and links".** Tie it to the course's own topics, or remove it.
7. **Old recordings with machine names (T4).** New recordings no longer get them.
