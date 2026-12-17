"""Planning a lecture deck in two validated passes (format "deck-2").

    outline  ->  check story, coverage, variety, visuals  ->  (one repair)
    details  ->  in batches of five, each validated against its layout  ->  (one repair)
    pacing   ->  minutes rescaled so the deck fills exactly the class length

Everything a model can get wrong that a program can detect is detected here, and the
model is told precisely what was wrong once before the attempt is abandoned. What a
program cannot detect — whether a diagram is the *right* diagram — is left to the
teacher, and every generated diagram's speaker notes say so.

No database, no files. `class_material_service` owns persistence, image retrieval
and rendering; this returns a validated plan and the provenance of the calls that
made it, so it can be tested with a stub model.
"""
import logging
import os
import time
from collections import Counter

from pydantic import ValidationError

from app.ai.llm.llm_client import llm_client, record_calls
from app.ai.materials import deck_sanitise
from app.ai.materials.deck_prompts import (
    OUTLINE_PROMPT, PROMPT_VERSION, REPAIR_SUFFIX, detail_prompt,
)
from app.schemas.deck import DeckOutline, DeckPlan, OutlineSlide, PlanSlide

logger = logging.getLogger(__name__)

BATCH = 4
OUTLINE_TIMEOUT, DETAIL_TIMEOUT = 120, 150
OUTLINE_CAP, DETAIL_CAP = 5000, 6000
# Groq's on-demand tier counts prompt plus *requested* completion against a per-
# minute token budget and refuses a request that exceeds it outright (HTTP 413), so
# every call's completion limit is sized from its own prompt.
TOKENS_PER_MINUTE = int(os.getenv("GROQ_TPM_LIMIT", "8000"))
SAFETY = 300
# Roughly what one fully written slide costs, with notes and a diagram or table.
TOKENS_PER_SLIDE = 750


def estimate_tokens(text: str) -> int:
    # Conservative: JSON-heavy English runs nearer 3.3 characters per token than 4.
    return int(len(text) / 3.3) + 1

FRAME_LAYOUTS = {"title", "roadmap", "recap", "objectives", "summary", "closing"}
# Used only when a slide arrives with no minutes at all.
DEFAULT_MINUTES = {
    "title": 1, "roadmap": 2, "recap": 3, "objectives": 2, "concept": 4,
    "image_focus": 4, "diagram_focus": 5, "process": 5, "comparison": 4,
    "worked_example": 7, "code": 6, "data": 4, "table": 4, "case_study": 6,
    "question": 4, "misconception": 3, "summary": 3, "closing": 2,
}


class UnusableDeck(ValueError):
    """The model could not produce a deck that passes validation, even after repair."""


def slide_budget(duration: int) -> int:
    # About one slide per four minutes: a lecture slide with a diagram or worked
    # example holds the room for longer than a bullet slide did.
    return max(8, min(26, duration // 4))


def topic_index(topics) -> str:
    lines = [f"{n}. {item.title}" + (f" (syllabus {item.number})"
                                      if getattr(item, "number", None) else "")
             for n, item in enumerate(topics, start=1)]
    return "TOPIC INDEX (use these numbers for \"topic\")\n" + (
        "\n".join(lines) or "(no topics allocated: use null everywhere)")


# ---- validation that pydantic cannot express ---------------------------------

def check_outline(outline: DeckOutline, topic_count: int, has_previous: bool
                  ) -> tuple[list[str], list[str]]:
    """Return (hard problems, soft problems).

    Hard problems make the deck wrong: a topic nobody teaches, a missing frame.
    Soft problems make it worse: monotony, too few layouts. Both are sent back to the
    model on the repair attempt; only hard ones still fail the deck afterwards.
    """
    hard, soft = [], []
    slides = outline.slides
    ids = [s.id for s in slides]
    if ids != list(range(1, len(slides) + 1)):
        hard.append(f"slide ids must run 1..{len(slides)} in order; got {ids}")
    if slides[0].layout != "title":
        hard.append("slide 1 must use layout 'title'")
    layouts = [s.layout for s in slides]
    for needed in ("roadmap", "summary", "closing"):
        if needed not in layouts:
            hard.append(f"the deck has no '{needed}' slide")
    if layouts and layouts[-1] != "closing":
        soft.append("the last slide should be the 'closing' slide")
    if "recap" in layouts and not has_previous:
        hard.append("there is no previous class, so remove the 'recap' slide")

    if topic_count:
        served = {s.topic for s in slides if s.topic is not None}
        unknown = sorted(t for t in served if t > topic_count)
        if unknown:
            hard.append(f"topic numbers {unknown} do not exist; the index has "
                        f"1..{topic_count}")
        missing = [t for t in range(1, topic_count + 1) if t not in served]
        if missing:
            hard.append(f"topics {missing} are not served by any slide; every topic "
                        "in the index needs at least one slide")
        unseen = [t for t in range(1, topic_count + 1)
                  if t in served and not any(s.topic == t and s.visual != "none"
                                             for s in slides)]
        if unseen:
            hard.append(f"topics {unseen} have no slide with a visual (diagram, "
                        "table, chart, code or image); give each one at least one")

    run = 1
    for before, after in zip(layouts, layouts[1:]):
        run = run + 1 if before == after else 1
        if run > 2:
            soft.append(f"layout '{after}' is used on more than two consecutive "
                        "slides; vary it")
            break
    distinct = len(set(layouts))
    wanted = 7 if len(slides) >= 12 else 5
    if distinct < wanted:
        soft.append(f"only {distinct} different layouts are used; use at least "
                    f"{wanted} by choosing the layout each idea actually needs")
    if "question" not in layouts:
        soft.append("there is no 'question' slide; add one after the second topic")
    visuals = sum(1 for s in slides if s.visual != "none")
    if visuals < max(2, topic_count):
        soft.append(f"only {visuals} slides carry a visual; most topics need a "
                    "diagram, table, code or image")
    return hard, soft


def normalise_minutes(minutes: list[int], layouts: list[str], duration: int
                      ) -> list[int]:
    """Rescale slide minutes so they add up to exactly `duration`.

    The model is told the total and still misses it — decks budgeted 53, 56, 84, 60
    and 66 minutes for a 60-minute class. Proportions are the model's judgement and
    are kept; the arithmetic is not left to it. Largest-remainder rounding keeps the
    total exact, the title slide stays at one minute, and nothing drops below one.
    """
    if not minutes:
        return minutes
    weights = [m if m > 0 else DEFAULT_MINUTES.get(layout, 3)
               for m, layout in zip(minutes, layouts)]
    fixed = {i for i, layout in enumerate(layouts) if layout == "title"}
    budget = duration - len(fixed)
    flexible = [i for i in range(len(weights)) if i not in fixed]
    if budget < len(flexible):  # absurdly short class: one minute each
        return [1] * len(weights)
    total = sum(weights[i] for i in flexible) or 1
    exact = {i: weights[i] * budget / total for i in flexible}
    result = {i: max(1, int(exact[i])) for i in flexible}
    shortfall = budget - sum(result.values())
    by_remainder = sorted(flexible, key=lambda i: exact[i] - int(exact[i]),
                          reverse=True)
    step = 0
    while shortfall != 0 and by_remainder:
        i = by_remainder[step % len(by_remainder)]
        if shortfall > 0:
            result[i] += 1
            shortfall -= 1
        elif result[i] > 1:
            result[i] -= 1
            shortfall += 1
        step += 1
        if step > 10 * len(by_remainder) + abs(shortfall) * 2:
            break
    return [1 if i in fixed else result[i] for i in range(len(weights))]


def fit_agenda(slides, duration: int) -> bool:
    """Rescale every roadmap's agenda so its minutes add up to the class length.

    The roadmap is the teacher's clock for the hour. The first real deck's agenda
    added up to 27 minutes for a 60-minute class, which makes the clock wrong on the
    second slide. Labels and proportions stay the model's; the sum is enforced.
    Returns True when anything changed.
    """
    changed = False
    for slide in slides:
        agenda = getattr(slide, "agenda", None) or []
        if not agenda or sum(item.minutes for item in agenda) == duration:
            continue
        fitted = normalise_minutes([item.minutes for item in agenda],
                                   ["agenda"] * len(agenda), duration)
        for item, minutes in zip(agenda, fitted):
            item.minutes = minutes
        changed = True
    return changed


def _problems(exc: ValidationError, limit: int = 12) -> list[str]:
    out = []
    for error in exc.errors()[:limit]:
        where = ".".join(str(p) for p in error.get("loc", ()))
        out.append(f"{where}: {error.get('msg')}")
    return out


# ---- the model calls -----------------------------------------------------------

class _Caller:
    """Calls the model, paces calls to the provider's budget, keeps provenance."""

    def __init__(self, provider: str | None):
        self.provider = provider or os.getenv("DECK_LLM_PROVIDER") or None
        self.calls: list[dict] = []
        self.last_provider: str | None = None
        self._window: list[tuple[float, int]] = []

    def _likely_groq(self) -> bool:
        return self.provider == "groq" or (self.provider is None
                                           and self.last_provider == "groq")

    def _wait_for_budget(self, need: int) -> None:
        """Sleep until the last minute's usage leaves room for `need` tokens.

        Without this, the second call of a deck lands inside the first call's minute,
        is refused, and the client falls through to a provider that may not be
        running. Waiting is cheaper than failing the whole deck.
        """
        if not self._likely_groq():
            return
        while True:
            now = time.monotonic()
            self._window = [(t, n) for t, n in self._window if now - t < 60]
            used = sum(n for _, n in self._window)
            if not self._window or used + need <= TOKENS_PER_MINUTE:
                return
            wait = 60 - (now - self._window[0][0]) + 1
            logger.info("Deck planner waiting %.0fs for the provider's token budget",
                        wait)
            time.sleep(max(1.0, wait))

    def __call__(self, prompt: str, timeout: int, cap: int) -> dict:
        prompt_tokens = estimate_tokens(prompt)
        limit = min(cap, TOKENS_PER_MINUTE - prompt_tokens - SAFETY)
        if limit < 1200:
            raise ValueError("the prompt leaves too little room for an answer")
        self._wait_for_budget(prompt_tokens + limit)
        with record_calls() as calls:
            raw = llm_client.generate_content(
                prompt=prompt, response_mime_type="application/json", max_retries=2,
                request_timeout=timeout, groq_completion_limit=limit,
                provider=self.provider, local_fallback=False,
            )
        self.calls.extend(calls)
        ok = next((c for c in reversed(calls) if c.get("ok")), None)
        if ok:
            self.last_provider = ok.get("provider")
            if self.last_provider == "groq":
                used = (ok.get("usage") or {}).get("total_tokens") or (
                    prompt_tokens + limit)
                self._window.append((time.monotonic(), int(used)))
        if not isinstance(raw, dict):
            raise ValueError("the model returned JSON that is not an object")
        return raw

    def meta(self) -> dict:
        ok = [c for c in self.calls if c.get("ok")]
        last = ok[-1] if ok else {}
        usage: Counter = Counter()
        for call in ok:
            for key, value in (call.get("usage") or {}).items():
                if isinstance(value, (int, float)):
                    usage[key] += value
        return {
            "provider": last.get("provider"),
            "model": last.get("model"),
            "prompt_version": PROMPT_VERSION,
            "usage": dict(usage) or None,
            "calls": len(ok),
            "providers_used": sorted({c.get("provider") for c in ok if c.get("provider")}),
        }


def _record_trims(trims: list[str], notes: list[str]) -> None:
    """Tell the teacher what was shortened, without burying the real notes.

    A deck that trimmed thirty labels is worth one line, not thirty: the teacher
    needs to know that trimming happened and where to look, not a catalogue.
    """
    if not trims:
        return
    logger.info("Deck text fitted to the slide: %s", trims)
    shown = trims[:3]
    more = f", and {len(trims) - 3} more" if len(trims) > 3 else ""
    notes.append("Text too long for a slide was shortened: "
                 + "; ".join(shown) + more + ".")


def _outline(call: _Caller, context: str, duration: int, topic_count: int,
             has_previous: bool, notes: list[str]) -> DeckOutline:
    base = OUTLINE_PROMPT.format(duration=duration, slide_budget=slide_budget(duration),
                                 context=context)
    prompt = base
    for attempt in (1, 2):
        try:
            raw = deck_sanitise.outline(call(prompt, OUTLINE_TIMEOUT, OUTLINE_CAP))
            _record_trims(deck_sanitise.fit_slides(raw, OutlineSlide), notes)
            outline = DeckOutline.model_validate(raw)
        except (ValidationError, ValueError) as exc:
            problems = (_problems(exc) if isinstance(exc, ValidationError)
                        else [str(exc)])
            logger.warning("Deck outline attempt %s invalid: %s", attempt, problems)
            if attempt == 2:
                raise UnusableDeck("The deck outline did not match the required "
                                   "structure. Retry it.") from exc
            prompt = base + REPAIR_SUFFIX.format(problems="\n".join(
                f"- {p}" for p in problems))
            continue
        hard, soft = check_outline(outline, topic_count, has_previous)
        if not hard and not soft:
            return outline
        if attempt == 2:
            if hard:
                raise UnusableDeck("The deck outline left out required parts: "
                                   + "; ".join(hard))
            notes.extend(f"Outline accepted with a weakness: {s}" for s in soft)
            return outline
        logger.info("Deck outline needs repair: %s", hard + soft)
        prompt = base + REPAIR_SUFFIX.format(
            problems="\n".join(f"- {p}" for p in hard + soft))
    raise AssertionError("unreachable")


def _outline_text(outline: DeckOutline) -> str:
    """One line per slide. Indented JSON of the same outline costs three times the
    tokens, and every batch carries it."""
    lines = []
    for s in outline.slides:
        lines.append(" | ".join([
            str(s.id), s.layout, f"topic {s.topic}" if s.topic else "-",
            f"{s.minutes} min", s.visual, s.heading, s.visual_brief or "",
        ]).rstrip(" |"))
    return "\n".join(lines)


def _batch_prompt(outline: DeckOutline, batch: list[int], outline_text: str,
                  context: str) -> str:
    chosen = [s for s in outline.slides if s.id in batch]
    return detail_prompt(
        batch[0], batch[-1], {s.layout for s in chosen},
        any(s.visual == "diagram" or s.layout == "diagram_focus" for s in chosen),
        any(s.visual == "image" or s.layout == "image_focus" for s in chosen),
        outline_text, context)


def _batches(outline: DeckOutline, outline_text: str, context: str
             ) -> list[list[int]]:
    """Split the deck so every batch's prompt plus answer fits the token budget."""
    ids = [s.id for s in outline.slides]
    batches, start = [], 0
    while start < len(ids):
        size = min(BATCH, len(ids) - start)
        while size > 1:
            batch = ids[start:start + size]
            prompt = _batch_prompt(outline, batch, outline_text, context)
            room = TOKENS_PER_MINUTE - estimate_tokens(prompt) - SAFETY
            if room >= TOKENS_PER_SLIDE * size + 400:
                break
            size -= 1
        batches.append(ids[start:start + size])
        start += size
    return batches


def _details(call: _Caller, context: str, outline: DeckOutline,
             notes: list[str]) -> list[PlanSlide]:
    """Write every slide in token-sized batches.

    A repair asks only for the slides that failed; the ones that validated are kept.
    Re-requesting a whole batch to fix one slide costs a minute of budget and risks
    breaking slides that were already right.
    """
    planned = {s.id: s for s in outline.slides}
    outline_text = _outline_text(outline)
    done: dict[int, PlanSlide] = {}
    for batch in _batches(outline, outline_text, context):
        pending = list(batch)
        problems: list[str] = []
        for attempt in (1, 2, 3):
            prompt = _batch_prompt(outline, pending, outline_text, context)
            if problems:
                prompt += REPAIR_SUFFIX.format(
                    problems="\n".join(f"- {p}" for p in problems))
            problems = []
            try:
                raw = call(prompt, DETAIL_TIMEOUT, DETAIL_CAP)
                items = raw.get("slides")
                if not isinstance(items, list):
                    raise ValueError("the answer has no 'slides' list")
                items = [deck_sanitise.slide(i) for i in items if isinstance(i, dict)]
                by_id = {i["id"]: i for i in items if isinstance(i.get("id"), int)}
                # Ids dropped but the right number of slides returned, in order.
                if not by_id and len(items) == len(pending):
                    by_id = dict(zip(pending, items))
                for slide_id in pending:
                    item = by_id.get(slide_id)
                    if item is None:
                        problems.append(f"slide {slide_id} is missing from the answer")
                        continue
                    agreed = planned[slide_id]
                    # The outline is the contract: framing fields are taken from it
                    # rather than trusted twice. The layout must match, because the
                    # content was written for it.
                    if item.get("layout") != agreed.layout:
                        problems.append(f"slide {slide_id} must keep layout "
                                        f"'{agreed.layout}', not '{item.get('layout')}'")
                        continue
                    item.update(id=slide_id, stage=agreed.stage, heading=agreed.heading,
                                topic=agreed.topic, minutes=agreed.minutes,
                                objective=item.get("objective") or agreed.objective)
                    try:
                        trims: list[str] = []
                        deck_sanitise.fit_to_schema(item, PlanSlide,
                                                    f"slide {slide_id}", trims)
                        _record_trims(trims, notes)
                        done[slide_id] = PlanSlide.model_validate(item)
                    except ValidationError as exc:
                        problems.extend(f"slide {slide_id}: {p}"
                                        for p in _problems(exc, limit=6))
            except (ValidationError, ValueError) as exc:
                problems.append(str(exc))
            pending = [i for i in pending if i not in done]
            if not pending:
                break
            logger.warning("Deck slides %s attempt %s invalid: %s", pending, attempt,
                           problems)
            if attempt == 3:
                raise UnusableDeck(
                    f"Slides {pending} could not be written to the required "
                    f"structure ({problems[0] if problems else 'no answer'}). Retry it.")
    return [done[s.id] for s in outline.slides]


def plan_deck(context: str, topics, duration: int, has_previous: bool,
              provider: str | None = None) -> tuple[dict, dict]:
    """Produce a validated `DeckPlan` as a dict, and the provenance of its calls.

    `context` is the shared grounding block (course, class, topics, neighbours).
    `provider` pins every call to one provider, for like-for-like comparisons; left
    unset it follows `DECK_LLM_PROVIDER`, then the client's normal fallback chain.
    """
    call = _Caller(provider)
    notes: list[str] = []
    grounded = context + "\n\n" + topic_index(topics)

    outline = _outline(call, grounded, duration, len(topics), has_previous, notes)
    slides = _details(call, grounded, outline, notes)

    planned_total = sum(s.minutes for s in slides)
    fitted = normalise_minutes([s.minutes for s in slides],
                               [s.layout for s in slides], duration)
    for slide, minutes in zip(slides, fitted):
        slide.minutes = minutes
    if abs(planned_total - duration) > 2:
        notes.append(f"The model planned {planned_total} minutes for a {duration}-"
                     "minute class; slide timings were rescaled to fit exactly.")
    if fit_agenda(slides, duration):
        notes.append(f"The roadmap's minutes were rescaled to add up to {duration}.")

    plan = DeckPlan(title=outline.title, subtitle=outline.subtitle, slides=slides,
                    notes=notes)
    return plan.model_dump(mode="json"), call.meta()
