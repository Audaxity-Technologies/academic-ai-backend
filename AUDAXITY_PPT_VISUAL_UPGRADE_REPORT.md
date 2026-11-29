# Audaxity — PPT Visual Quality Upgrade

**Date:** 29 November 2026
**Scope:** the class presentation (`ppt` material kind), end to end: what the model is asked for, how its answer is validated, how diagrams and images are produced, how slides are drawn, and how the result is checked.
**Model held constant for the comparison:** `openai/gpt-oss-120b` via Groq, the model that produced every deck already in the database.

---

## 1. Summary

The previous decks were not a styling problem. The slide contract allowed a heading, at most five bullets and a sentence *describing* a drawing — so the renderer could only ever draw a heading and five bullets, and every deck came out as fifteen identical slides with the bottom half empty and a beige "DRAW …" box where a diagram should have been.

This change replaces the contract, the planner and the renderer:

- **A structured slide plan in two validated passes.** The model first writes the *story* of the lecture (slide purpose, layout, claim heading, source topic, minutes, visual need), which is checked for topic coverage, layout variety and visual density; then it writes the full content of each slide in token-sized batches, each validated against what its layout requires.
- **18 layouts** chosen by content, not one template: roadmap, recap, objectives, concept, diagram focus, image focus, process, comparison, worked example, code, data (chart), table, case study, question, misconception, summary, closing, plus the title.
- **A deterministic diagram engine** drawing 13 diagram kinds (flowchart, architecture, block, process, sequence, ER, network in four topologies, tree, mind map, timeline, concept map, layered stack, cycle) as **native, editable PowerPoint shapes**, from node-and-edge data the validator has already proved consistent.
- **Openly licensed images** from Wikimedia Commons, accepted only under reusable licences and only when the result's own metadata matches what the slide asked for, with attribution on the slide and a credits slide.
- **A design system** (tokens, 12-column grid, type scale with floors) shared by every layout.
- **Visual QA through real PowerPoint**: every deck rendered to PNG by PowerPoint itself, laid out on a contact sheet, inspected, fixed and re-rendered.

**Verified result on DEMO-COA-PHY class 1, same model, same topics:** 1 layout → 11 layouts; 0 drawn visuals → 3 diagrams (block, flowchart-as-process, ER), highlighted SQL, two structured comparisons, a misconception slide, a case study; slide minutes 53 → exactly 60. Before/after images are in `outputs/deck_qa/`.

What is **not** done is listed honestly in §12. The two most important: LibreOffice rendering was not tested (it is not installed here), and image *relevance* is keyword-gated, so a retrieved image can be on-topic without showing exactly what was asked.

---

## 2. What the existing output actually looked like

Inspected by rendering the existing class 1 deck (`81ecc7b0…pptx`, GPT-OSS 120B, `materials-1`) through PowerPoint, not by reading the code:

| Problem | Evidence |
|---|---|
| One layout for every slide | 15 of 15 content slides: eyebrow, heading, rule, three bullets |
| Half of every slide empty | bullets occupy the top ~40% |
| No diagrams | slides 5, 8, 10: "DRAW two tables with a line from foreign key…" in a beige box — describing an ER diagram the renderer could have drawn |
| Code as a bullet | slide 6: `SELECT name FROM Employees JOIN …` set as a bullet |
| A comparison that is not one | slide 12: four bullets |
| Agenda as a list | slide 2: five bullets, no proportion |
| Pacing wrong | slide minutes added to 53 for a 60-minute class (classes 2–5: 56, 84, 60, 66) |
| Tiny chrome | 11–12pt labels and footers |

The root cause was the schema, so the fix starts there.

---

## 3. The pipeline

```
course + class + allocated topics + neighbouring classes
        │
        ▼
OUTLINE  (one call)                 deck_prompts.OUTLINE_PROMPT
  story arc, layout per slide, claim headings, topic refs, minutes, visual need
        │  deck_sanitise.outline  → DeckOutline validation
        │  check_outline: every topic served, frame present, each topic has a visual,
        │                 ≤2 consecutive same layouts, ≥7 layouts for ≥12 slides
        │  one repair call with the exact problems, if needed
        ▼
DETAILS  (batches of ≤4 slides)     deck_prompts.detail_prompt
  only the contracts for the layouts in this batch
        │  deck_sanitise.slide (formatting noise only) → PlanSlide validation
        │  repair asks again ONLY for the slides that failed (up to 2 repairs)
        ▼
ARITHMETIC                          deck_planner.normalise_minutes / fit_agenda
  slide minutes and roadmap minutes rescaled to exactly the class length
        ▼
IMAGES                              images.fetch_images
  Wikimedia Commons, licence + relevance gated, stored per material
        ▼
RENDER                              ppt_builder.build_deck  (+ design, diagrams)
        ▼
QA                                  scripts/deck_qa.py  (PowerPoint → PNG → contact sheet)
```

The model describes content. It never chooses colours, positions or fonts, and never writes diagram code. The planner returns `(content, provenance)`; `class_material_service` owns persistence, image retrieval and rendering.

---

## 4. The slide plan contract (`app/schemas/deck.py`, format `deck-2`)

Every slide carries: `id`, `stage` (open · motivate · prerequisite · define · explain · visualise · example · apply · misconception · check · summarise · close), `layout`, `heading` (a claim, ≤70 chars), `objective`, `topic` (1-based index into the allocated syllabus topics), `minutes`, `message` (the takeaway), `speaker_notes` (required), and the content its layout needs.

Each layout declares required content and the validator refuses a slide without it:

| Layout | Requires | Drawn as |
|---|---|---|
| roadmap | agenda | equal cards + proportional time bar with a clock |
| recap | points | checklist + "Today" panel |
| objectives | points | numbered cards, verb highlighted |
| concept | definition | definition panel, points, optional diagram or image |
| diagram_focus | diagram | large diagram, "Notice" panel, caption |
| image_focus | image | contain-fitted image, numbered annotations, attribution |
| process | ≥3 steps | numbered cards joined by arrows |
| comparison | comparison | aspect × two columns, conclusion bar |
| worked_example | problem, ≥2 steps, result | problem / numbered steps / code / result |
| code | code | dark panel, Pygments highlighting, line numbers, noted lines highlighted, output box |
| data | chart | native PowerPoint chart with axis titles; "Illustrative values" tag when the data is not real |
| table | table | native table in deck colours |
| case_study | case | scenario / problem / analysis / solution |
| question | questions | large numbered questions + think-pair-share |
| misconception | misconceptions | belief ✗ → reality ✓ |
| summary | points | numbered takeaway bands (or points + concept map) |
| closing | points | practice panel + next-class panel |

Bounds that encode the lecture hall: code ≤16 lines and ≤72 characters a line; diagrams ≤10 nodes; labels ≤40 characters; tables ≤6 columns × 7 rows; chart series must match categories and non-pie charts must name both axes; a chart must declare `source: syllabus | standard | illustrative`.

**Diagrams are data.** `DiagramSpec` validation refuses: an edge to a node that does not exist; duplicate node ids; self-loops (except in sequences); an unconnected node in a flowchart, process, tree, ER, concept map, architecture, mind map or sequence diagram; an ER diagram with no attributes.

---

## 5. Diagram engine (`app/ai/materials/diagrams.py`)

**Why native shapes, not Mermaid or Graphviz.** None of Graphviz, Mermaid CLI or a headless browser exists on this machine, and depending on one in production adds a system binary to every deployment. Native shapes need nothing, render identically in PowerPoint and LibreOffice, stay crisp at any projector resolution, and — the deciding reason — a teacher can click a box and correct a label, which no pasted PNG allows.

| Kind | Layout |
|---|---|
| flowchart, process, block, architecture, concept_map | layered: longest-path ranks, barycentre ordering to reduce crossings, left-to-right unless much wider than deep |
| tree | layered, top to bottom |
| er | entities as header + attribute tables (PK/FK marked), relationship label, cardinality at each end |
| sequence | participants, dashed lifelines, numbered messages in time order |
| timeline | axis with markers, labels alternating above/below |
| layered | full-width bands, top layer first |
| cycle; network ring/mesh | ring |
| mindmap; network star | radial, hub in brand colour |
| network bus | bus line with drops |

Connectors are computed, not glued: each runs boundary-to-boundary, clipped to the true outline of a box, diamond or ellipse. **An edge that would pass through another node is routed around it** (three segments above or below the obstacles) — found necessary on the real class 1 block diagram, where `Product → OrderDetail` ran straight through `Order`. Drawing order is lines → nodes → edge labels, so a label is never hidden behind a node.

Every generated diagram's speaker notes end with "Check the diagram labels before class." The diagram is the model's content laid out deterministically; it is not presented as a verified technical diagram.

---

## 6. Images (`app/ai/materials/images.py`)

- **Source:** Wikimedia Commons API; the model supplies `subject`, `search` phrases and `must_mention` words — never a URL.
- **Licence:** accepted — public domain, CC0, CC BY, CC BY-SA. Refused — NC, ND, fair use, anything marked non-free.
- **Relevance gate:** at least half of the `must_mention` terms must appear, at least one in the file's own title; multi-word terms must match as phrases.
- **Ranking among qualified results:** words of the subject in the title; for a requested photo, JPEG preferred and titles containing "diagram / concept / logo / screenshot / chart / map…" pushed down.
- **Only for layouts that draw images** (`image_focus`, `concept`).
- **Placement:** contain-fit, never stretched; author · licence · source under the image; a credits slide listing every image with its source page.
- **Failure:** never fails the deck. The slide renders without the image and the deck's notes say why.
- **No generated images.** The product has no image model; nothing generated is presented as a photograph.
- Switch off with `DECK_IMAGES=off`.

**Live test (real Wikimedia, two test requests):** "opened hard disk drive" → *Seagate U4 hard disk drive front view*, CC0 — on topic but not the inside of the drive that was asked for. "network router device" → first *Router on a stick concept* (a VLAN diagram, CC BY-SA); after adding subject-aware ranking and the photo preference → *Network router ZyXel USG20*, CC0, a real photograph. Both placed without distortion, attributed on the slide and on the credits slide.

Two defects found and fixed during QA: a "Lua error" screenshot passed the first gate on the single word "error" and was credited for a case-study slide that cannot display images; both the gate and the layout restriction above came from that.

---

## 7. Design system (`app/ai/materials/design.py`)

- 16:9, 13.333 × 7.5 in; 0.6 in margins; 12-column grid with 0.3 in gutters.
- Palette: navy `#0B2A4A` (structure), blue `#2563EB` (emphasis), teal (examples, practice), amber (questions, misconceptions), red only on a misconception's wrong belief; neutral ink/slate/surface. No gradients.
- Type: Calibri, Consolas for code (both ship with Office; LibreOffice substitutes metric-compatible fonts).
- Scale: heading 34pt (fits down to 26), body 24pt, student-readable text never below 16pt, diagram labels 15–24pt, diagram detail and captions ≥14pt, chrome (eyebrow, minutes, footer, slide number) 12–13pt.
- Every slide: eyebrow ("TOPIC 2 · WORKED EXAMPLE") colour-coded by purpose, claim heading, minutes pill, footer with course and `n / N`, takeaway bar where the slide has a message.
- Text fitting estimates wrapping and steps the size down to the layout's floor; the **longest single word must fit its box**, which is what stopped "Foundati / ons".
- Lists use **native PowerPoint bullets and numbering**, so PowerPoint itself flows them (separate boxes per item produced uneven gaps when a wrap estimate was off).

---

## 8. Visual QA — what was actually done

Tooling: `scripts/render_deck.ps1` exports every slide through **Microsoft PowerPoint 16** (read-only, no window); `scripts/deck_qa.py` builds a contact sheet and flags any slide whose pixels touch the outer edge band.

Iterations on DEMO-COA-PHY class 1, same saved GPT-OSS plan throughout (`outputs/deck_qa/class1-plan-gpt-oss-120b.json`), so every change is the renderer's:

| Render | Defects seen in the PowerPoint output | Fix |
|---|---|---|
| baseline | §2 | the whole change |
| 1 | "Foundati/ons" broken mid-word; roadmap minutes summed to 27 for 60; diagram labels ~13pt and nodes using ~60% of the frame; `Product→OrderDetail` edge through `Order`; ER entities small; uneven list gaps; half-empty process and worked-example panels; irrelevant credited image; subtitle repeating the title | longest-word fit; agenda rescaled to class length; larger nodes and labels; obstacle routing; larger ER tables; native bullets; content-fitted panels; stricter image gate and layout restriction; duplicate subtitle suppressed |
| 2 | native-bullet lists set at the 17pt floor because the definition panel took a fixed 1.75 in | definition panel sized to its text |
| 3 | font audit of every run: 11pt diagram detail lines, 15pt steps and case-study text, captions down to 12pt | floors raised: diagram detail/captions ≥14pt, student text ≥16pt |
| 4 | edge label "order_id" partly hidden by a node | labels drawn last |
| final | — | contact sheet `outputs/deck_qa/class1-after-contact-sheet.png` |

The automatic edge check flags slide 1 on every run: that is the title slide's deliberate full-height accent bar, not overflow.

---

## 9. Comparison (model held constant)

| | Before (`materials-1`) | After (`deck-2`) |
|---|---|---|
| Model | GPT-OSS 120B (Groq) | GPT-OSS 120B (Groq, pinned) |
| Slides | 16 | 17 |
| Distinct layouts | 1 (+ title) | 11 (+ title) |
| Drawn diagrams | 0 (3 "DRAW" text boxes) | 3 — block, ER, and a three-stage process |
| Code | SQL as a bullet | highlighted SQL in a worked example with steps and result |
| Comparisons | 1 bullet list | 2 structured aspect-by-aspect comparisons |
| Slide minutes | 53 for 60 | exactly 60 |
| Roadmap | bullet list | cards + time bar adding to 60 |
| Model calls / time | 1 call | 10 calls, 588 s, 31.7k tokens |

`outputs/deck_qa/before-after-class1.png` shows four pairs of corresponding slides.

**Through the product API** (DEMO-COA-PHY class 6, "Key-Value Modeling & Design", no previous deck — a new material, no existing record touched; logged in as the demo faculty account; provider chain as configured):

| | Result |
|---|---|
| `POST …/materials/ppt` | 202, status `generating` |
| Ready after | 272 s |
| Provenance | `gemini-3.8-flash`, `deck-2` — Gemini returned 503 "high demand" on an early call and the chain fell through as designed |
| Plan | 16 slides, exactly 60 minutes, **13 distinct layouts**: roadmap, recap, objectives, concept, 2 × diagram focus (layered keyspace bands, consistent-hashing ring), table, question, comparison, standalone JSON code slide with line notes, worked example, misconception, case study, summary, closing |
| Notes recorded | "The roadmap's minutes were rescaled to add up to 60." |
| Download | 200, `application/vnd.openxmlformats-officedocument.presentationml.presentation`, 88 KB, opens in PowerPoint |

PowerPoint inspection of that deck found one real defect — on the six-node consistent-hashing ring, node detail lines spilled out of their shapes and edge labels sat on top of nodes. Fixed in the engine (larger ring nodes, edge labels moved to the nearest clear position, a node's secondary detail line steps down to 13pt and is left off rather than overflow) and the stored file re-rendered in place from its unchanged content. On that slide the per-node detail ("Primary for Key 101, replica for Key 204") is therefore no longer shown; it remains in the stored plan.

---

## 10. Integration

- `generation.generate_material("ppt")` delegates to `deck_planner.plan_deck`; the old single-shot `PPT_PROMPT` is removed so there is exactly one path that produces decks.
- `class_material_service.run_generation` validates the plan as `DeckPlan`, retrieves images into `outputs/class_materials/assets/<material_id>/`, stores the plan **with its asset metadata and notes** as the material's content, and renders through the same `build_deck`.
- **One renderer.** Decks stored in the previous format (`DeckSpec`) are upgraded to the plan format by `upgrade_v1` and drawn by the same code; the old drawing instruction moves to the speaker notes. `scripts/seed_teaching_demo.py` still works unchanged.
- **Teacher dashboard:** the class workspace previews a deck-2 plan as the shape of the hour — layout, claim heading, minutes, what each slide shows (diagram kind, code language, chart with "illustrative values" where applicable), what the generator adjusted, and image credits. Older decks keep their previous preview. The deck hint now says generation takes a few minutes.
- Provider: follows the client's normal chain; `DECK_LLM_PROVIDER=groq` pins it (used for the comparison). `GROQ_TPM_LIMIT` (default 8000) sizes the calls.

---

## 11. The token budget is the real constraint

The existing GPT-OSS setup runs on Groq's on-demand tier: **8,000 tokens per minute, counting the prompt plus the requested completion**, refused outright (HTTP 413) when one request exceeds it. The first run of the planner failed exactly there.

The planner is built for it: each detail batch carries only the contracts for its own layouts; the outline travels as one compact line per slide; each call's completion limit is computed from its own prompt; batches shrink when the budget is tight; and the planner waits for the next minute rather than letting a call be refused and fall through to Ollama, which is not running.

The cost is time: **~10 minutes and 10 calls for one 17-slide deck** on this tier (31.7k tokens means at least four minutes at 8k/min whatever the code does). The frontend polls for 15 minutes and the server's stall threshold is 15 minutes, so this fits, with less margin than before. A paid Groq tier, or Gemini when it is not returning 503, brings it to roughly one or two minutes.

---

## 12. Limitations and what was not done

- **LibreOffice was not tested.** It is not installed on this machine. Every render above is Microsoft PowerPoint's. The deck uses only standard shapes, connectors, native charts, tables and bullets, and fonts with metric-compatible LibreOffice substitutes, but that is an expectation, not a verification.
- **Image relevance is keyword-gated, not visual.** It reliably refuses unrelated images and non-reusable licences; it cannot confirm an image shows the specific view requested (the disk was a front view, not the internals).
- **No AI-generated illustrations** — no image model is configured, so "generate original illustrations when supported" is not implemented.
- **Not every layout or diagram kind has been produced by a real model yet.** Across class 1 (GPT-OSS) and class 6 (through the API) the real output exercised every layout except `data` (charts) and `image_focus`, and the block, ER, layered and ring-style network diagrams. Charts, image-focus slides, and sequence / timeline / cycle / mind-map / tree diagrams are verified by tests and by the live image check, not yet by a generated deck.
- **Content quality is still the model's.** Two of class 1's headings are labels rather than claims ("Today's agenda and time allocation"), and the model sometimes writes more points than a panel comfortably holds; the renderer keeps them at ≥16pt rather than dropping content.
- **Slower generation** on the current Groq tier (§11).
- **Provenance records only the provider of the last successful call.** A deck is now several calls and can mix providers (class 6 began on a Gemini 503); the planner computes `providers_used` but the material row has a single provider column, so the mix is not yet stored.
- **Diagram detail lines can be dropped** when they cannot fit at a readable size (the class 6 ring); labels never are.
- **No automated visual regression** beyond the edge-contact check; inspection is a person (or a reviewing model) looking at the contact sheet.
- **Regenerating still replaces** the previous deck (no versioning) — unchanged by this work.
- One unrelated test, `tests/test_lecture_voice.py::test_a_language_the_model_cannot_speak_is_refused`, fails because the `soundfile` package is not installed in this environment; the voice service was not touched.

---

## 13. Tests

- `tests/test_deck_pipeline.py` — 44 tests: schema refusals; sanitiser behaviour on the noise real output produced; outline checks; pacing (including the 84-minute case); all 16 diagram cases lay out inside the frame with no overlapping nodes; every layout renders with nothing outside the slide and no text under 11pt and speaker notes on every slide; illustrative charts labelled; previous format still renders; licence and relevance gates; image fetch with attribution, contain-fit proportions and credits slide (mocked HTTP); planner end to end against a stub model.
- `tests/test_teaching_planner.py` — deck fixture updated to the deck-2 format; generation → `.pptx` download still verified through the API.
- Deck, planner and teaching-document suites: **88 passed**. Whole backend suite: **509 passed, 9 skipped, 1 failed** (the `soundfile` environment issue above).
- Frontend: `tsc --noEmit` clean.

Run: `PYTHONPATH=. uv run --with pytest pytest tests/test_deck_pipeline.py`

---

## 14. Files

**New (backend):** `app/schemas/deck.py`, `app/ai/materials/deck_prompts.py`, `deck_planner.py`, `deck_sanitise.py`, `design.py`, `diagrams.py`, `images.py`; `scripts/render_deck.ps1`, `scripts/deck_qa.py`, `scripts/preview_deck.py`; `tests/test_deck_pipeline.py`.
**Rewritten:** `app/ai/materials/ppt_builder.py` (same entry point `build_deck`).
**Modified:** `app/ai/materials/generation.py`, `app/ai/materials/prompts.py` (old deck prompt removed), `app/schemas/class_material.py`, `app/services/class_material_service.py`, `tests/test_teaching_planner.py`.
**Frontend:** `app/components/workspace/class-materials.tsx`, `app/teaching.css`, `app/lib/api/teaching.ts`.
**QA artefacts (not committed, `outputs/` is ignored):** `outputs/deck_qa/`.

## 15. How to reproduce

```
# a deck for any planned class, without touching the database
PYTHONPATH=. uv run python scripts/preview_deck.py <planned_class_id> <out_dir> --provider groq
# re-render a saved plan with no model call
PYTHONPATH=. uv run python scripts/preview_deck.py <planned_class_id> <out_dir> --from-plan plan.json
# PowerPoint render + contact sheet
uv run python scripts/deck_qa.py <out_dir>/deck.pptx <out_dir>/render
```
