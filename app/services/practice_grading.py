"""What a practice question is, and what counts as answering it correctly.

Until now every practice question was a four-option multiple choice, graded by comparing
one integer, and difficulty was a property of the whole exam. This module is the one place
that knows about question kinds and difficulty, so the five services that read graded
answers ask here rather than each reaching into the JSONB with its own assumptions.

Two kinds of question, and the difference matters:

* **Auto-graded** — single choice, multiple select, true or false, a number within a
  tolerance, a blank with accepted spellings. These have a right answer the system holds,
  so they are scored and they feed topic mastery.
* **Open response** — short and long answers. Nobody has supplied a marking scheme, and a
  model's opinion of a paragraph is not a grade. These are *practice*: the student gets
  the model answer to compare against and a deterministic hint about which rubric points
  their wording does not appear to touch, they rate their own understanding, and the
  question contributes **nothing** to mastery. Saying "not scored" is honest; inventing a
  score is not.

Backward compatibility is deliberate. A question with no `kind` is a single choice, which
is what every stored question is; a question with no `difficulty` inherits the exam's.
Every answer field is optional, so a client that sends only `choice` and `seconds` is
still a valid submission.
"""
import re
import unicodedata

SINGLE_CHOICE = "single_choice"
MULTIPLE_SELECT = "multiple_select"
TRUE_FALSE = "true_false"
NUMERIC = "numeric"
FILL_BLANK = "fill_blank"
SHORT_ANSWER = "short_answer"
LONG_ANSWER = "long_answer"

# Kinds the system can mark, because it holds the right answer.
AUTO_GRADED_KINDS = (SINGLE_CHOICE, MULTIPLE_SELECT, TRUE_FALSE, NUMERIC, FILL_BLANK)
# Kinds nobody has a marking scheme for. Practised, never scored.
OPEN_RESPONSE_KINDS = (SHORT_ANSWER, LONG_ANSWER)
QUESTION_KINDS = AUTO_GRADED_KINDS + OPEN_RESPONSE_KINDS

# Kinds presented as a list of options to pick from.
CHOICE_KINDS = (SINGLE_CHOICE, MULTIPLE_SELECT, TRUE_FALSE)

DIFFICULTIES = ("easy", "medium", "hard")

TRUE_FALSE_OPTIONS = ["True", "False"]

# Words too common to say anything about whether a rubric point was covered.
STOP_WORDS = frozenset("""
a an the and or but if then than that this these those is are was were be been being
of in on at to for from with without by as it its into over under about between
can could may might must shall should will would do does did not no nor so such
there their them they he she his her you your we our i me my
""".split())


def normalize(text) -> str:
    """Casefolded, accent-folded, whitespace-collapsed, punctuation-stripped."""
    if not isinstance(text, str):
        return ""
    folded = unicodedata.normalize("NFKD", text)
    folded = "".join(char for char in folded if not unicodedata.combining(char))
    return " ".join(re.sub(r"[^\w\s]", " ", folded).casefold().split())


def words(text) -> set[str]:
    return {word for word in normalize(text).split()
            if len(word) > 2 and word not in STOP_WORDS}


def question_kind(question) -> str:
    """A stored question with no kind is a single choice, which is what they all were."""
    kind = (question or {}).get("kind")
    return kind if kind in QUESTION_KINDS else SINGLE_CHOICE


def question_difficulty(question, exam_difficulty: str) -> str:
    """This question's own difficulty, falling back to the exam's.

    Difficulty used to live only on the exam, so every stored question inherits it. A
    mixed set can now say that one question is hard and the next is easy, which is what
    lets a difficulty-weighted mastery estimate mean anything within a single exam.
    """
    value = (question or {}).get("difficulty")
    return value if value in DIFFICULTIES else exam_difficulty


def is_auto_graded(question) -> bool:
    return question_kind(question) in AUTO_GRADED_KINDS


def option_labels(question) -> list[str]:
    options = (question or {}).get("options")
    if isinstance(options, list) and options:
        return [str(option) for option in options]
    return TRUE_FALSE_OPTIONS if question_kind(question) == TRUE_FALSE else []


# --- Reading a stored answer ----------------------------------------------------------

def was_answered(feedback) -> bool:
    """Did the student put anything down at all?

    Asked of a stored feedback entry, which is why it checks every response field rather
    than only `choice`: a short answer or a multiple select leaves `choice` empty.
    """
    entry = feedback or {}
    if entry.get("choice") is not None or entry.get("value") is not None:
        return True
    if entry.get("selected"):
        return True
    return bool((entry.get("text") or "").strip())


def feedback_kind(feedback) -> str:
    kind = (feedback or {}).get("kind")
    return kind if kind in QUESTION_KINDS else SINGLE_CHOICE


def is_scored(feedback) -> bool:
    """Was this question marked? False for an open response, which is not a failure."""
    entry = feedback or {}
    if "graded" in entry:
        return bool(entry["graded"])
    return feedback_kind(entry) in AUTO_GRADED_KINDS


def was_correct(feedback):
    """True, False, or None when the question was never scored.

    `None` is the important case: a question nobody marked is not a question the student
    got wrong, so every caller has to decide what to do with it rather than letting
    `bool(None)` quietly count it as a mistake.
    """
    entry = feedback or {}
    if not is_scored(entry) or not was_answered(entry):
        return None
    value = entry.get("correct")
    return bool(value) if value is not None else None


def is_incorrect(feedback) -> bool:
    """A scored, answered question the student got wrong. Used to rank weak topics."""
    return was_correct(feedback) is False


# --- Marking ---------------------------------------------------------------------------

def grade_answer(question, answer, exam_difficulty: str) -> dict:
    """Mark one answer, or record honestly that it was not marked.

    `answer` is a validated `ExamAnswer`. The returned dict is merged into the stored
    feedback entry, so everything a review screen needs is decided once, here, at
    submission time.
    """
    kind = question_kind(question)
    difficulty = question_difficulty(question, exam_difficulty)
    base = {"kind": kind, "difficulty": difficulty,
            "correct_index": question.get("correct_index"),
            "explanation": question.get("explanation", ""),
            "lecture_ids": question.get("lecture_ids") or [],
            "related_concept": question.get("related_concept"),
            "expected": expected_answer(question),
            "graded": kind in AUTO_GRADED_KINDS,
            "correct": None, "why_wrong": None, "rubric": None,
            "model_answer": None}

    if kind in OPEN_RESPONSE_KINDS:
        # Not scored. The student compares their wording with the model answer and the
        # rubric points, and rates their own understanding.
        base["model_answer"] = question.get("model_answer")
        base["rubric"] = rubric_coverage(question, answer.text)
        return base

    answered = answer_present(kind, answer)
    if not answered:
        return base
    correct = mark(kind, question, answer)
    base["correct"] = correct
    if not correct:
        base["why_wrong"] = why_wrong(kind, question, answer)
    return base


def answer_present(kind: str, answer) -> bool:
    if kind in (SINGLE_CHOICE, TRUE_FALSE):
        return answer.choice is not None
    if kind == MULTIPLE_SELECT:
        return bool(answer.selected)
    if kind == NUMERIC:
        return answer.value is not None
    if kind == FILL_BLANK:
        return bool((answer.text or "").strip())
    return bool((answer.text or "").strip())


def mark(kind: str, question, answer) -> bool:
    if kind in (SINGLE_CHOICE, TRUE_FALSE):
        return answer.choice == question.get("correct_index")
    if kind == MULTIPLE_SELECT:
        expected = {index for index in (question.get("correct_indexes") or [])}
        # Every right option and no wrong one. Partial credit would need a marking
        # scheme nobody has supplied.
        return bool(expected) and set(answer.selected or []) == expected
    if kind == NUMERIC:
        target = question.get("correct_value")
        if target is None or answer.value is None:
            return False
        tolerance = question.get("tolerance")
        tolerance = abs(float(tolerance)) if isinstance(tolerance, (int, float)) else 0.0
        return abs(float(answer.value) - float(target)) <= tolerance
    if kind == FILL_BLANK:
        accepted = {normalize(value) for value in (question.get("accepted") or [])}
        return bool(accepted) and normalize(answer.text) in accepted
    return False


def expected_answer(question) -> str | None:
    """The right answer in words, so a review screen never has to re-derive it."""
    kind = question_kind(question)
    labels = option_labels(question)
    if kind in (SINGLE_CHOICE, TRUE_FALSE):
        index = question.get("correct_index")
        if isinstance(index, int) and 0 <= index < len(labels):
            return labels[index]
        return None
    if kind == MULTIPLE_SELECT:
        chosen = [labels[index] for index in sorted(question.get("correct_indexes") or [])
                  if isinstance(index, int) and 0 <= index < len(labels)]
        return ", ".join(chosen) or None
    if kind == NUMERIC:
        target = question.get("correct_value")
        if target is None:
            return None
        tolerance = question.get("tolerance")
        unit = question.get("unit") or ""
        text = f"{target}{' ' + unit if unit else ''}"
        if isinstance(tolerance, (int, float)) and tolerance:
            text += f" (± {tolerance})"
        return text
    if kind == FILL_BLANK:
        accepted = [str(value) for value in (question.get("accepted") or [])]
        return accepted[0] if accepted else None
    return question.get("model_answer")


def why_wrong(kind: str, question, answer) -> str | None:
    """Why the answer the student actually gave is not the right one.

    Drawn from what the question already stores, so it states a fact about this
    question rather than a generated opinion about the student.
    """
    labels = option_labels(question)
    if kind in (SINGLE_CHOICE, TRUE_FALSE):
        chosen = (labels[answer.choice]
                  if isinstance(answer.choice, int) and 0 <= answer.choice < len(labels)
                  else None)
        notes = question.get("option_notes") or {}
        note = notes.get(str(answer.choice)) if isinstance(notes, dict) else None
        if note:
            return f"You chose “{chosen}”. {note}"
        if chosen:
            return f"You chose “{chosen}”, which is not the answer this question wants."
        return None
    if kind == MULTIPLE_SELECT:
        expected = set(question.get("correct_indexes") or [])
        given = set(answer.selected or [])
        missed = [labels[index] for index in sorted(expected - given)
                  if 0 <= index < len(labels)]
        extra = [labels[index] for index in sorted(given - expected)
                 if 0 <= index < len(labels)]
        parts = []
        if missed:
            parts.append(f"missed {', '.join(missed)}")
        if extra:
            parts.append(f"also selected {', '.join(extra)}")
        return f"You {' and '.join(parts)}." if parts else None
    if kind == NUMERIC:
        tolerance = question.get("tolerance")
        within = (f" within ± {tolerance}"
                  if isinstance(tolerance, (int, float)) and tolerance else "")
        return (f"You answered {answer.value}, which is not "
                f"{question.get('correct_value')}{within}.")
    if kind == FILL_BLANK:
        return f"“{(answer.text or '').strip()}” is not one of the accepted answers."
    return None


def rubric_coverage(question, text) -> list[dict] | None:
    """Which rubric points the student's wording appears to touch.

    Deterministic word overlap, and labelled as a prompt rather than a mark. It can be
    wrong in both directions — a right answer in different words looks uncovered — which
    is exactly why an open response is never scored from it.
    """
    points = question.get("rubric_points")
    if not isinstance(points, list) or not points:
        return None
    written = words(text)
    coverage = []
    for point in points:
        label = str(point)
        expected = words(label)
        overlap = len(expected & written)
        coverage.append({
            "point": label,
            # Half the meaningful words of the point is enough to call it mentioned.
            "mentioned": bool(expected) and overlap * 2 >= len(expected),
            "matched_words": overlap,
        })
    return coverage


def summarize_result(feedback: list[dict]) -> dict:
    """Score, denominator and what fell outside it.

    `total` counts the questions that were actually marked, so a score is never reported
    out of a denominator that includes questions nobody scored.
    """
    scored = [entry for entry in feedback if is_scored(entry)]
    return {
        "score": sum(1 for entry in scored if was_correct(entry) is True),
        "total": len(scored),
        "unanswered": sum(1 for entry in scored if not was_answered(entry)),
        "open_responses": sum(1 for entry in feedback if not is_scored(entry)),
        "answered_open_responses": sum(1 for entry in feedback
                                       if not is_scored(entry) and was_answered(entry)),
    }
