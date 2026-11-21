# Notes: what is there, what was just added, what is worth adding next

The notes are the centre of Minutes, so this is written about them specifically: what the
note format already holds, what the reader was and was not doing with it, and the
candidate enhancements ranked by what they cost against what they give.

Opinions here are marked as opinions. Measurements are marked as measurements.

## 1. What a note already contains

`NoteContent` is richer than the reader has been using:

| Field | Used before | Used now |
| --- | --- | --- |
| `title`, `summary` | Shown | Shown, and anchored |
| `learning_objectives` | Shown as a list | Anchored per objective |
| `sections[].heading`, `.explanation` | Shown | Anchored |
| `sections[].formulas[]` | Plain text in a `<pre>` | **Typeset** |
| `sections[].diagram.mermaid_code` | **Printed as source in a collapsed block** | **Drawn** |
| `sections[].definitions[]` | Collapsed `<details>` | Anchored |
| `sections[].examples[]` | Shown | Anchored |
| `sections[].instructor_emphasis[]` | Joined into one blockquote | **Drives the lecture's stress points** |
| `sections[].common_misconceptions[]` | Collapsed list | **Drives the lecture's warnings** |
| `questions_and_answers[]` | Collapsed | Anchored |
| `revision_summary` | Shown | Anchored |

The finding worth stating plainly: **a diagram was being generated for every section of
every note, and the reader printed its source code inside a collapsed `<details>`.** The
AI had been drawing diagrams nobody ever saw. That is now the cheapest quality win in the
product and it is done.

`instructor_emphasis` is the most undervalued field in the schema. It is what the actual
human teacher stressed in the actual lecture, extracted from the transcript. For a
generated lecture it is worth more than the explanation text.

## 2. What was added in this pass

### Rendered diagrams and typeset formulas

Mermaid draws the diagram the note already carries; KaTeX typesets the formulas. Both
load through a dynamic `import()` and **fall back to the previous rendering** if the
dependency is missing or the generated syntax is invalid — a diagram the model wrote
badly is a diagram, not a crash.

### Lecture mode

The thing this pass was for. The notes deliver a lecture about themselves: the page
scrolls to each element as it is discussed, marks it, reveals its diagram as the teacher
reaches it, and speaks.

The design decision that matters is in `lecture_script_service.py`: a beat's `speech` is
rejected if it mostly repeats the note text it points at. A narrated document that reads
itself aloud is worse than reading it yourself — you can read faster than anyone can
talk. So the script is validated to be *teaching about* the page rather than reciting it,
and anchors are validated to point at elements that actually exist.

What this is not: it is not a video, not an avatar, and not a real lecture recording. It
is a scripted walkthrough with synthetic narration, and the interface says so.

### Ten defects found by actually running it

Worth recording, because each was invisible to the unit tests and only a live run exposed
them.

1. **The prompt described the beat shape without enumerating the legal values.** The model
   answered `intent: "show the shape of a parabola"`, `emphasis: ""` and
   `pause_after: true`, and the schema failed the whole script. Fixed in two places: the
   prompt now lists the allowed values, and presentation hints are coerced on the way in.
   Anchors are deliberately *not* coerced — they name a real element, and a wrong one
   scrolls the reader to nothing.
2. **`instructor_emphasis` had no anchor.** The prompt told the model to build beats from
   it; `anchor_targets` never offered one, so the model invented `section:0.emphasis` and
   the script was rejected. The most valuable field for a lecture was the one thing the
   lecture could not point at. It now has an anchor, and the reader renders each point
   separately so each can be marked.
3. **The generator logged the exception type, not the reason.** A 502 with only
   `ValueError` in the log is undiagnosable; it now logs which rule fired.
4. **`start()` played a stale beat list.** It loaded the script and called `run` in the
   same tick, so the closure still held the empty list, beat zero came back undefined and
   the lecture reached "done" before it began. The beats are read through a ref now. A
   related bug had "Play again" resume from the last beat and finish instantly.

5. **The voices route was swallowed by `/notes/{note_id}`.** FastAPI matches routes in
   registration order, and `notes_router` was registered twenty-five lines before the
   voice router, so a request for `/notes/lecture-voices` was parsed as a note id and
   rejected as a malformed UUID. The player's one call to discover the server voice
   therefore always failed, it fell back to the browser's voices exactly as designed for a
   server with no engine, and the whole local-model integration was unreachable from the
   interface while appearing to work. Nothing logged an error, because every individual
   piece behaved correctly. A two-segment path would not have helped —
   `/notes/lecture/{lecture_id}` already exists — so the router is reordered and a test
   now asserts through the app that a real request reaches the route.
6. **An installed model that cannot load returned 500.** The machine this was built on had
   the package installed and the weights half-downloaded, so the engine advertised itself
   and then failed. The player only falls back on a 503, so a 500 stopped the lecture
   instead of reverting to the browser voice. A load failure is now remembered, reported
   with its reason, and translated to "cannot speak" rather than "server is broken".

7. **`opening` and `closing` came back as beat objects.** Generating the first Hindi
   lecture failed with a 502 every time: the model returned
   `opening: {anchor, action, intent, speech, …}` instead of a sentence. Its reading was
   reasonable — every other field the prompt described is a beat, and nothing said these
   two were plain strings. Fixed in the prompt, which now spells out the three top-level
   keys and says "not an object, not an array", and in the schema, which unwraps a beat
   (or a list of them) by taking its `speech`. Unwrapping is safe here in a way that
   coercing an anchor is not: an opening is spoken over the title, so a wrong value cannot
   send the reader to the wrong element. An opening with no words still fails.

8. **The Hindi lecture spoke three lines in English.** Caught by listening, not by
   reading output: a listener said it was "a few words of Hindi and the rest English".
   Measured, the script was 57% Devanagari overall, but three of twenty-one spoken lines
   were whole English sentences — and they were the note's own `instructor_emphasis` and
   `common_misconceptions`, read out verbatim. The prompt had told the model to say what
   appears on the page "as it is written there", meaning short names; the model applied it
   to whole sentences, which is a fair reading of what it was told. Three bad lines out of
   twenty-one is 14%, under the echo guard's 40% threshold, so nothing refused it.

   Fixed in the prompt, which now says that rule covers short names only and never whole
   sentences, and backed by a check that cannot be talked around: for a language with its
   own script, each spoken line is tested for characters in that script's unicode range,
   and more than 10% of lines failing rejects the script. Latin-script languages are
   deliberately exempt, because no character test can tell a French lecture from an
   English one. A spoken formula is not judged either — `x = (-b ± √(b² - 4ac)) / (2a)` is
   full of Latin letters and says nothing about the language it was read in, so a line
   needs at least two real words before it can be called English.

   The regenerated lecture scores zero non-Hindi lines.

9. **Hindi captions read aloud in an English voice.** Reported as "the captions are in
   Hindi but the voice is in English", and the script was by then entirely Hindi, so this
   was the player, not the writing. Two faults, both about one question — which engine
   speaks:

   The decision was made inside the language picker, from `serverInfo`, which is fetched
   when the player opens. A student who chose Hindi before that request came back hit
   `serverInfo === null`, which the code read as "no server voice", and was left on the
   device's English voice for the whole session — reading Devanagari aloud in English. The
   answer was never revisited once it arrived. Choosing at a moment in time was the error:
   the engine now follows from what the server can speak and which language is selected,
   recomputed whenever either changes, and nothing is decided while the answer is still
   unknown. "We have not asked yet" and "there is no server voice" are different answers
   and were being treated as one. A student who picks an engine themselves is never
   overridden.

   Second, the device's voice picker stayed on screen while the server voice was
   speaking, naming "Microsoft Heera — English (India)" beside Hindi captions. Anyone
   reading that would conclude the lecture was being spoken in English, whether or not it
   was. It is now shown only when this device is the one speaking.

   Verified by picking Hindi 120 ms after opening the player — far inside the race — and
   confirming the engine still resolves to the server, the browser's speech never starts,
   and every beat's audio comes from Kokoro.

10. **The audio endpoint spoke the wrong language's script.** The one that actually
    caused "the voice speaks two or three words in Hindi, the rest English", reported
    three times before it was found, because the first two investigations fixed real but
    unrelated faults and never questioned where the *text* came from.

    `language` was passed to the synthesiser to pick the voice, and not to the lookup
    that fetches the script:

        script = existing_script(db, note.id, style or DEFAULT_STYLE)

    With no language argument that defaults to `en-IN`, so `?language=hi` fetched the
    **English** script and spoke its English sentences in a Hindi voice, while the player
    displayed the Hindi captions it had loaded separately. The two scripts have different
    lengths — 16 lines against 19 — so caption and audio also drifted apart beat by beat.

    Nothing looked wrong from any single vantage point. Every request returned 200. Every
    caption was correct Hindi. The script in the database was correct Hindi. Kokoro's
    Hindi G2P was verified correct at the phoneme level. The defect lived in the one
    place nobody had compared: whether the audio and the caption came from the same row.

    One argument added, plus a refusal for an unknown language code, because
    `existing_script` falls back to the default language and that fallback is this bug.

    The lesson is about where to look, not what to type. Three investigations started from
    the symptom "sounds English" and reasoned downward through the player and the voice —
    the layers that had been changed most recently. The bug was in the layer nobody had
    touched since it was written, and it would have been found immediately by asking the
    endpoint what text it was speaking rather than asking the player what it was doing.

Six of these ten — the route shadowing, the 500, the wrapped opening, the English
lines in the Hindi lecture, the English voice over Hindi captions and the wrong script
behind the audio — were invisible in every other way:
the tests passed, the logs were clean, and the feature simply was not there. Both were
found by calling the running server rather than by reading the code — and the last of them only by listening to the result.

A third thing worth recording is a *wrong* diagnosis. The weights download appeared to
stall at 67 MB for six minutes, and it was reported as stalled. It was not:
`huggingface_hub` writes in large buffered chunks, so the file size sits flat and then
jumps hundreds of megabytes at once. A progress check that watches file size needs to know
that, or it invents a failure that is not happening.

One robustness guard came out of the same session: a beat never advances faster than its
caption can be read, so a device with no working audio degrades into a paced captioned
walkthrough instead of flashing through every beat in two seconds.

## 2a. The voice: which open model, and why licence decided it

Added after the first pass, when the browser's own voices proved to be the weakest part of
lecture mode.

### Licence ruled out the two most-recommended models

This is the finding worth carrying forward, because every comparison blog ranks on quality
and buries the licence:

| Model | Licence | Usable in a product students pay for? |
| --- | --- | --- |
| **Kokoro-82M** | **Apache 2.0, weights included** | **Yes** |
| Indic Parler-TTS | Apache 2.0 | Yes |
| IndicF5 (AI4Bharat) | MIT | Yes |
| Piper | GPL-3.0 (previously MIT) | Care needed — copyleft |
| XTTS-v2 | Coqui Public Model License | **No — non-commercial** |
| F5-TTS | CC-BY-NC-4.0 weights | **No — non-commercial** |

XTTS-v2 and F5-TTS are the two most frequently recommended open voices and **neither can
ship in Minutes**. Checking the model card rather than the blog post is the whole lesson.

**Kokoro-82M** is what went in: Apache 2.0 including the weights, 82M parameters so it runs
on CPU without a GPU bill, 54 voices across 8 languages, and its own card states it is
already deployed in commercial APIs.

### Why audio is cached per line

A lecture script is written once and replayed many times, so audio is synthesised per beat
and cached on disk keyed by a hash of the exact text, language and voice. A note lectured a
thousand times costs one synthesis.

That is also the argument for a local model over a hosted one. Cartesia and ElevenLabs
charge per character on every call; with a cache the marginal cost of a replay is zero
either way, but the *first* play of every beat of every note is a bill that a local model
simply does not have. Keyed by content rather than by beat position, so editing one beat
does not invalidate the audio for the rest, and two notes that happen to say the same
sentence share a clip.

### The accent trade-off, which is not what you would expect

**Kokoro has no Indian-English voice.** Its English voices are American and British. A
Windows machine with Microsoft Heera or Ravi has a *better accent* for an Indian classroom
than Kokoro does, even though Kokoro is the more natural-sounding model.

So the default is deliberately split rather than picking one engine for everything:

* **English** — the browser's own `en-IN` voice, because accent beats naturalness here.
* **Hindi and the other languages Kokoro speaks** — Kokoro, because it is clearly better
  than whatever the OS happens to have.

The interface says this where the choice is made rather than deciding silently. If a better
`en-IN` open model appears — IndicF5 and Indic Parler-TTS are the candidates, both
commercially licensed — it slots in behind the same engine interface.

## 2b. Lectures in another language

The notes stay in the language they were written in. **Only the spoken explanation
changes**, so a student reads the English page while hearing it explained in Hindi — which
is what a bilingual classroom actually sounds like, and it avoids translating a teacher's
approved material, which is a separate decision with separate approval needs.

Twenty languages are offered for the script, Indian languages first. Two rules go into the
prompt and matter more than the language list:

1. **Headings, terms, formulas and labels are said as they appear on the page.** The
   student is reading the original while listening; if the lecture translated a heading,
   the lecture and the page would stop matching.
2. **Indian languages keep technical terms in English.** Saying "transitive dependency" in
   the middle of a Hindi sentence is what a real lecturer does. Inventing a Hindi calque
   for an established term is not, and it would leave the student unable to find the word
   in the exam.

A script is stored per (note, style, language), so a Hindi explanation and an English one
coexist for the same note. Nine of the twenty languages have a local voice; for the rest
the script is written in that language and spoken by the browser's voices where the device
has one, and the player says which case applies rather than failing quietly.

## 3. Ranked candidates for what comes next

Ranked by value for effort, in my judgement, with the technology named.

### 3.1 A better voice — largely addressed, see section 2a

Kokoro-82M is now wired in behind the engine interface, with per-line caching and a
language picker. What remains is an Indian-English open voice, which Kokoro does not have:
IndicF5 (MIT) and Indic Parler-TTS (Apache 2.0) are the commercially-licensed candidates.

The original note, kept because the reasoning still holds. `SpeechSynthesis` uses whatever voices the
student's operating system has: free, offline, no key, and on a Windows machine with the
default voices it sounds like a 2010 satnav. Everything else about lecture mode is
undermined by it.

**The accent is Indian English by default**, which matters more than it sounds: a teacher
in an Indian classroom reading Indian notes should not sound American. `listVoices` ranks
`en-IN` first, then other South Asian English, then any English, and
`PREFERRED_LOCALE` is set on the utterance even when no voice is chosen, because some
engines honour `lang` alone. Verified on this machine: Microsoft Heera and Ravi are both
`en-IN` and the player selects Heera over the three US voices without being asked. Where
no Indian voice is installed the player **says so** rather than quietly using an American
one — adding an `en-IN` voice in the system speech settings fixes it.

A hosted voice would still be better, and this is where it goes.

The architecture anticipates this: `SpeechEngine` in `app/lib/lecture/speech.ts` is an
interface with one implementation. A hosted voice means a second implementation, a
backend proxy route so the key never reaches the browser, and caching audio per beat so a
replay costs nothing.

Vendor comparisons are mostly vendor-authored and disagree on the leader, so treat the
numbers as starting points and run your own test. Reported figures: Cartesia Sonic 4
Turbo at roughly 40 ms time-to-first-audio and about $0.038 per 1,000 characters;
ElevenLabs positioned for premium narration with a free tier and $5/month for 30,000
characters; Deepgram Aura aimed at real-time use. Self-hosted options — Kokoro, Piper —
were not covered by the sources found and would remove per-replay cost entirely, which
matters for a product where a student may replay a lecture many times.

**The caching point is the commercial one.** A lecture script is written once and stored.
Audio per beat can be too. A note lectured a thousand times then costs one synthesis, not
a thousand.

### 3.2 Interactive graphs from the formulas — high value

A note holds `formulas[]` as strings. A formula a student can *move* teaches more than one
they can read, and the lecture can drive it: "watch what happens to the curve as I raise
this coefficient."

**JSXGraph** is the recommendation: dependency-free, about 160 KB, built for exactly this,
with ARIA attributes and semantic HTML for screen readers — which matters because an
interactive graph is otherwise an accessibility regression. Desmos has a simpler embed API
and GeoGebra a larger feature set; both are heavier and hosted.

The work is a new optional note field — a plot specification per formula — and a generator
step that writes it. The formula strings are not reliably LaTeX today, so a plottable
expression has to be produced deliberately rather than parsed out hopefully.

### 3.3 Movable simulations — high value, real scope

What you asked about. Two viable routes, and the choice matters:

**Curated embeds.** PhET is the benchmark for research-validated educational simulations.
Embed by topic, with a mapping from syllabus topic to simulation. Low effort, high
quality, limited to the topics someone else has built.

**Generated micro-simulations.** The **MicroSims** framework (arXiv 2511.19864) is
precisely this idea: lightweight interactive educational simulations, generated by AI, on
a p5.js foundation, embedded by iframe. Unlimited coverage, variable quality, and it means
**running generated code in the browser**.

That last point is the one to design for rather than discover. Generated JavaScript must
run in a sandboxed iframe with no access to the parent, no network, and no credentials —
a compromised or merely buggy simulation must not be able to read the student's session.
`securityLevel: "strict"` is already set on Mermaid for the same reason.

### 3.4 Lecture mode, deeper — medium value

Now that the skeleton exists, each of these is small:

* **A pointer.** A visible cursor or underline that tracks the sentence inside a long
  explanation, not just the element.
* **Annotation.** Let the lecture draw on a diagram — circle a node, number the steps in
  order as it walks them. Mermaid output is SVG, so this is reachable.
* **Interruption.** A "wait, explain that again" button that pauses and asks the tutor
  about the current beat, with the beat as context. The AI tutor already exists; this
  wires it to the lecture's position.
* **Checkpoints.** Pause mid-lecture and ask one question from the note's own
  `questions_and_answers`, then feed the answer into the mastery engine. This connects
  lecture mode to the evidence model rather than leaving it a nice player.
* **Resume.** Remember where a student stopped.

### 3.5 Notes themselves — medium value

* **Student annotation.** Highlights and margin notes on a teacher's note, private to the
  student. The bookmark model already proves the pattern.
* **Translation.** A note rendered in another language, with the original a click away.
  High value in Indian classrooms specifically; the structured format makes it tractable.
* **Cross-note linking.** A concept named in two notes should link. The syllabus topics
  and embeddings to do this already exist.
* **Audio export.** The lecture as a downloadable file for an offline commute. Follows
  directly from 3.1.

### 3.6 Deliberately not recommended

* **An avatar or talking head.** Expensive, uncanny, and it competes with the notes for
  attention. The notes moving is the better metaphor: the student watches the material,
  not a face.
* **Video export.** Large, slow, and it throws away the interactivity that makes this
  better than a recording.
* **Live collaborative notes.** A different product.

## 4. If I had to pick three

1. **A hosted voice with per-beat audio caching.** It is the difference between a demo
   and something a student chooses to use, and the interface for it is already in place.
2. **Lecture checkpoints that feed mastery.** It turns a player into part of the academic
   loop, which is the product's actual claim.
3. **JSXGraph plots from formulas.** The clearest "this is not a PDF" moment in a
   demonstration.

## Sources

- [SpeechSynthesisUtterance: boundary event — MDN](https://developer.mozilla.org/en-US/docs/Web/API/SpeechSynthesisUtterance/onboundary)
- [Highlighting — Readium speech docs](https://readium.org/speech/docs/Highlighting.html)
- [JSXGraph — Dynamic Mathematics with JavaScript](https://jsxgraph.uni-bayreuth.de/home/)
- [JSXGraph: Getting Started](https://jsxgraph.uni-bayreuth.de/home/start/gettingstarted/)
- [MicroSims: AI-generated interactive educational simulations (arXiv)](https://arxiv.org/html/2511.19864v1)
- [awesome-interactive-math](https://github.com/Pomax/awesome-interactive-math)
- [Best text to speech APIs in 2026 — Deepgram](https://deepgram.com/blog/best-text-to-speech-apis-2026)
- [Best TTS APIs 2026 compared — Speechify (vendor-authored)](https://speechify.ai/blog/best-tts-providers-2026-comparison)
- [Best Text to Speech APIs for Developers — Fish Audio (vendor-authored)](https://fish.audio/blog/top-tts-apis-developer-comparison-2026/)
