# Presenting Audaxity

A 7-minute walkthrough that works without internet or AI, with three optional live AI
moments. Everyone and everything in it is invented, and each institution's name ends in
"(sample)".

## Before you present

1. Start it from `academic-ai-backend`, then open http://localhost:8080. Keep the window
   open; closing it stops the demo.

   ```powershell
   .\.venv\Scripts\python.exe -m scripts.prototype
   ```

2. On the day, start it fresh instead, so the dates are current and nothing you clicked in
   rehearsal is used up (about a minute):

   ```powershell
   .\.venv\Scripts\python.exe -m scripts.prototype reset
   ```

3. Check whether the AI can answer (uses one request from each service):

   ```powershell
   .\.venv\Scripts\python.exe -m scripts.prototype check
   ```

   If either says NOT READY, skip the steps marked **Live AI**. The free limits are small:
   20 Gemini requests and 100 Groq requests a day, shared with everything else that uses
   the same keys. Don't spend them rehearsing.
4. Sign in to the three accounts ahead of time, in three separate browser profiles or
   browsers. One browser holds one account at a time.

| Role | Email | Who they are |
| --- | --- | --- |
| Teacher | `kavya@demo-college.example` | Kavya Iyer, teaching Design and Analysis of Algorithms |
| Student | `undergrad3@demo-college.example` | Priya Nair, strong in some topics, not others |
| Administrator | `registrar@demo-college.example` | Meera Krishnan, registrar |

The password for all of them is `MinutesDemo!2026`. They exist only on this computer.

## The walkthrough

### 1. The idea (30 seconds)

Open http://localhost:8080. "A lecture is heard once and mostly forgotten. Audaxity turns
it into something every student can study, and shows the college whether it worked."

### 2. The teacher (2 minutes), as Kavya

1. **Overview.** "Two things are waiting for her. Nothing reaches students until she says so."
2. **Review notes**, then **Review them**. Open the Huffman coding note, scroll to the
   diagram, and publish it.
3. Back to Overview, **Check them**. "She mentioned a quiz at the end of class. It was
   picked up from what she said, with her own words beside it." Approve it.
4. **Classes.** "The whole term, planned from the syllabus. Ten held, class 11 is next."

### 3. The student (3 minutes), as Priya

1. **Home.** Refresh. The note and the quiz Kavya just approved are there.
2. **Exam coming up?** Type `5 hours, easy examples, everything important` and press
   **Make my plan**. "One sentence, and the syllabus is cut to fit the time she has, using
   only her teacher's notes. This step uses no AI, so it is instant and costs nothing."
3. **Practise, Past papers, Patterns.** "Huffman coding came up in all three years."
4. **Track.** "Taught and understood are measured separately. It shows what she is starting
   to forget, and what to do about it."
5. **Live AI:** press **Ask AI tutor** and ask
   `Why does greedy work for fractional knapsack but fail for 0/1 knapsack?` The answer
   comes from her own lectures and names them. Press **Listen** to hear it.

### 4. The college (1 minute), as Meera

1. **Progress overview.** "One sentence says what needs attention."
2. **Students.** "Which topics are worth teaching again. It describes the class and never
   names a student."

## Questions you may get

- **Are these real students?** No. All people, answers and past papers are invented. The
  lecture notes in this sample were written by hand to show the format.
- **What if the AI is wrong?** Lecture notes wait for the teacher's approval. The tutor
  answers from the approved notes and shows which lecture it used.
- **What if the AI is unavailable?** It says so and asks you to try again. It does not
  switch to a weaker model for anything a student learns from.
- **Is it live anywhere?** Not yet. This runs on one computer.

## If something goes wrong

- **"The prototype is still running"** on reset: close the other window first.
- **The page does not load:** wait a few seconds after starting, then refresh.
- **The tutor says it is over its limit:** carry on with the next step.
- **The voice sounds different:** the natural voice was unavailable, so the browser's own
  voice read it. Skip voice for that presentation.
