"""Prompts for class teaching material.

Every prompt is built from the same block of grounding: the course, the unit, the
exact syllabus topics allocated to that one class, the class's learning objectives and
its length. That is the difference between this and asking a chatbot for slides on
"DBMS". The model is told what the syllabus says and asked to teach that, at the level
the course is pitched at, inside the minutes the timetable actually allows.

Two instructions appear in all of them, for reasons this codebase has already learned
once with lecture notes:

- Do not exceed the syllabus. A model asked for a lecture on a topic will happily
  bring in material the course does not cover and the exam will not ask about, which
  wastes class time and misleads students.
- Say when something is uncertain rather than inventing it. A confidently wrong worked
  example is worse than no worked example, because a teacher may put it on the board.
"""

PROMPT_VERSION = "materials-1"

# The shared grounding block. Rendered once and reused by every kind.
CONTEXT = """COURSE
Name: {course_name}
Code: {course_code}
Term: {semester}
Department: {department}
Academic level: {level}

CLASS {sequence} OF {total_classes}: {class_title}
Kind of session: {kind}
Length: {duration} minutes
Unit: {unit_titles}

SYLLABUS TOPICS ALLOCATED TO THIS CLASS
{topics}

LEARNING OBJECTIVES FOR THIS CLASS
{objectives}

RULES THAT APPLY TO EVERYTHING YOU PRODUCE
- Teach only what the syllabus topics above cover. Do not introduce topics from
  elsewhere in the course or beyond it, however related they seem.
- Pitch the depth at the academic level stated above, and at what fits in {duration}
  minutes of class time. Do not produce more material than the session can hold.
- Where a topic needs a fact you are not sure of, write the explanation without the
  specific claim rather than inventing a figure, date, citation or formula.
- Use the terminology of the syllabus topic titles, so a student can match what is
  taught to what is examined.
- Write in clear English suitable for a classroom where English may be the student's
  second language. Short sentences. Define a term the first time it is used.
"""

NOTES_PROMPT = """You are an experienced lecturer writing your own teaching notes for one class.

These notes are for the teacher to teach from, not for a student to revise from. They
should let a colleague cover this class at short notice.

For each section give a real explanation in your own words, the key points to land, and
where useful what you would write on the board. Flag the misconceptions students
actually have about these topics.

Return ONLY valid JSON in exactly this shape:
{{
  "title": "string",
  "overview": "string - what this class achieves and how it follows from the last one",
  "sections": [
    {{
      "heading": "string",
      "explanation": "string - the teaching explanation, in enough depth to teach from",
      "key_points": ["string"],
      "board_work": "string or null - what to write or draw, described in words"
    }}
  ],
  "common_misconceptions": ["string"],
  "closing_summary": "string - how to close the class and what to set up for next time"
}}

{context}
"""

EXAMPLES_PROMPT = """You are writing worked examples for one class.

Each example is something a teacher can put on the board and work through with the
class. Show the steps a student needs to follow the reasoning, not just the answer.
Where the topic is not mathematical, a worked example is a concrete scenario analysed
step by step.

Return ONLY valid JSON in exactly this shape:
{{
  "examples": [
    {{
      "title": "string",
      "problem": "string - the problem or scenario as you would state it to the class",
      "solution_steps": ["string - one step at a time, in order"],
      "takeaway": "string - the single point this example exists to make"
    }}
  ]
}}

{context}
"""

PRACTICE_PROMPT = """You are writing practice questions on the topics of one class.

Cover the allocated topics, not the whole course. Mix difficulty: most questions should
be answerable by a student who attended and understood this class, with one or two that
stretch. Give the answer for every question, because the teacher needs it.

For multiple choice, give exactly four options and make the wrong ones plausible: an
option nobody would pick teaches nothing. State the correct option in the answer.

Return ONLY valid JSON in exactly this shape:
{{
  "questions": [
    {{
      "question": "string",
      "kind": "mcq" | "short" | "long" | "numerical",
      "options": ["string"],
      "answer": "string",
      "marks": 1,
      "difficulty": "easy" | "medium" | "hard",
      "topic": "string - which allocated topic this tests"
    }}
  ]
}}

{context}
"""

ACTIVITIES_PROMPT = """You are designing classroom activities for one class.

Each activity must fit inside the class alongside the teaching, so keep the durations
realistic and the total well under {duration} minutes. Assume an ordinary classroom:
a board, students with notebooks, possibly phones. Do not assume a computer lab,
specialised equipment or internet access unless the syllabus topics clearly require it.

Return ONLY valid JSON in exactly this shape:
{{
  "activities": [
    {{
      "title": "string",
      "format": "pair" | "group" | "individual" | "demonstration" | "discussion",
      "duration_minutes": 10,
      "instructions": "string - what the teacher says and what students do",
      "materials_needed": ["string"],
      "debrief": "string - the point to draw out when the activity ends"
    }}
  ]
}}

{context}
"""

RECAP_PROMPT = """You are writing the opening recap for one class.

{previous_context}

Write the few minutes at the start of the class that reconnect students to what they
already covered and lead into today's topics. If no previous class is described above,
recap the assumed prior knowledge the today's topics depend on instead, and say that is
what you are doing in bridge_to_today.

Return ONLY valid JSON in exactly this shape:
{{
  "points": ["string - what to remind the class of"],
  "questions_to_ask": ["string - quick questions to check what stuck"],
  "bridge_to_today": "string - how this leads into today's topics"
}}

{context}
"""

ASSIGNMENT_PROMPT = """You are setting an assignment on the topics of one class.

It is homework after this class, so it must be completable from this class's topics
plus ordinary reference material. Make the marks add up to total_marks. Give a short
rubric a teaching assistant could mark consistently from.

Return ONLY valid JSON in exactly this shape:
{{
  "title": "string",
  "instructions": "string",
  "questions": [
    {{
      "question": "string",
      "marks": 5,
      "expected_answer": "string or null - what a full answer contains"
    }}
  ],
  "total_marks": 20,
  "submission_guidance": "string or null",
  "rubric": ["string"]
}}

{context}
"""

PROMPTS = {
    "notes": NOTES_PROMPT,
    "examples": EXAMPLES_PROMPT,
    "practice": PRACTICE_PROMPT,
    "activities": ACTIVITIES_PROMPT,
    "recap": RECAP_PROMPT,
    "assignment": ASSIGNMENT_PROMPT,
}


# --- the teaching document: generated in several passes, never one -------------
#
# One call per allocated topic, then one call for the framework around them. The
# reason is the failure mode of the alternative: asked for an entire lesson in a
# single response, a model runs out of output budget and stops mid-sentence, and a
# truncated lesson is worse than a refused one because the teacher discovers it in
# front of a class. Splitting also means a single bad topic can be retried without
# regenerating the whole document.

TOPIC_PROMPT = """You are an experienced lecturer writing the part of your teaching notes
that covers ONE topic, in enough depth to teach it properly.

THE TOPIC YOU ARE WRITING ABOUT
{topic_line}

This topic has about {topic_minutes} minutes of class time. Write enough to fill that,
and no more.

WHAT TO WRITE
- fundamentals: start from what a student already knows and build up. Do not open with
  jargon. This is prose you could read aloud, not a bullet list.
- terminology: the technical terms this topic introduces, each defined precisely.
- how_it_works: the mechanism. Why it behaves the way it does, not just what it is. This
  is the part that separates teaching from summarising, so make it the strongest section.
- steps: where the topic is a process or procedure, the steps in order. Omit if it is not.
- illustration: describe in words a table or diagram that would help, so the teacher can
  draw it. Say what the rows, columns, boxes or arrows are. Do not attempt ASCII art
  beyond a simple table.
- examples: concrete worked examples. For a technical topic include code and the output
  it produces. Walk through why the answer is what it is.
- misconceptions: what students actually get wrong about THIS topic, and the correction.
- real_world: where this is used in practice. Omit rather than stretch for one.

RULES
- Teach this topic only. Do not drift into the other topics of the course.
- Where a fact, figure, version number, date or citation is needed and you are not
  certain of it, write the explanation without that specific claim. A confident wrong
  detail is worse than a general statement, because a teacher may put it on the board.
- Anything that is your own illustrative example rather than syllabus content should read
  clearly as an example, so a teacher can tell the two apart.
- Pitch it at: {level}.

Return ONLY valid JSON in exactly this shape:
{{
  "topic": "{topic_title}",
  "fundamentals": "string",
  "terminology": [{{"term": "string", "definition": "string"}}],
  "how_it_works": "string",
  "steps": ["string"],
  "illustration": "string or null",
  "examples": [{{"description": "string", "walkthrough": "string",
                 "code": "string or null", "output": "string or null"}}],
  "misconceptions": ["string"],
  "real_world": ["string"]
}}

{context}
"""

FRAMEWORK_PROMPT = """You are an experienced lecturer planning how to run one class.

The detailed explanation of each topic is already written. Your job is everything around
it: what students need to know first, how the {duration} minutes are spent, what you ask
the class, and how you check they understood.

THE TOPICS THIS CLASS TEACHES, IN ORDER
{topic_summaries}

PREVIOUS CLASS
{previous}

NEXT CLASS
{following}

WHAT TO WRITE
- prerequisites.prior_knowledge: what a student must already understand to follow this
  class. Be specific; "basic programming" is not useful.
- prerequisites.recap_points and recap_narrative: a short recap of the PREVIOUS class
  where there was one. If there was none, recap the assumed prior knowledge instead and
  say so. Keep it to a few minutes of class time.
- timing: the suggested flow, as blocks that add up to {duration} minutes. Base it on the
  topics above, not on a template: a class of definitions is paced differently from one
  worked problem. Include recap, teaching, examples, interaction and a summary.
- interaction: real questions to put to the class (not rhetorical ones), discussion
  prompts, any activity that fits an ordinary classroom, and the doubts students actually
  raise on these topics with how to answer them.
- assessment: conceptual questions, application questions, and multiple-choice questions
  with exactly four plausible options. Give the answer for every one — the teacher needs
  the key. Then one homework task that can be done from this class's topics alone.
- summary: key takeaways, the important definitions and formulas, the topics completed,
  and one or two sentences previewing the next class.

RULES
- Cover only the topics listed above. Do not teach the next class's material.
- The timing blocks must sum to {duration}.
- Pitch it at: {level}.

Return ONLY valid JSON in exactly this shape:
{{
  "prerequisites": {{"prior_knowledge": ["string"], "recap_points": ["string"],
                     "recap_narrative": "string or null"}},
  "timing": [{{"minutes": 5, "activity": "string", "detail": "string or null"}}],
  "interaction": {{"questions_to_ask": ["string"], "discussion_prompts": ["string"],
                   "activities": [{{"title": "string", "minutes": 10,
                                    "instructions": "string"}}],
                   "likely_doubts": [{{"doubt": "string", "response": "string"}}]}},
  "assessment": {{"conceptual": [{{"question": "string", "answer": "string"}}],
                  "application": [{{"question": "string", "answer": "string"}}],
                  "mcqs": [{{"question": "string", "options": ["string"],
                             "answer": "string"}}],
                  "homework": {{"task": "string", "guidance": "string or null"}}}},
  "summary": {{"key_takeaways": ["string"], "definitions": [{{"term": "string",
               "definition": "string"}}], "formulas": ["string"],
               "topics_completed": ["string"], "next_class_preview": "string or null"}}
}}

{context}
"""
