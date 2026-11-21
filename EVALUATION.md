# Syllabus alignment evaluation suite

This suite measures whether the existing alignment engine's predictions can be trusted.
It does not change how alignment works, and it is not a second alignment engine: every
run executes the production `SyllabusAlignmentEngine` described in [SYLLABUS.md](SYLLABUS.md).

The question it answers is not "what coverage percentage do we report?" but "when the
system tells a teacher a topic was taught, is that true, and is there transcript
evidence for it?" A correct `not_covered` counts for as much as a correct `covered`;
a false positive is the dangerous error, because it tells a class something was
explained when it never was.

## 1. Architecture audit

What the evaluation reuses as-is:

| Component | Reused how |
| --- | --- |
| `SyllabusAlignmentEngine.align` | Executed directly. Chunking, overlap, embedding, retrieval, verification, evidence validation and multi-chunk aggregation all run unmodified |
| `transcript_chunks` | Used by both the pipeline and the dry-run estimator, so estimates track the real chunk size and overlap |
| pgvector retrieval | `EvaluationEngine.retrieve` calls `super().retrieve` and only records what came back |
| `verification_prompt` | Sent byte for byte, so a provider comparison is a fair test |
| `topic_scope`, `SyllabusTopic` | The syllabus version under evaluation is a real confirmed version |
| `llm_client` | The same client, with the configured chain by default |

Two seams were added to production code, both additive:

1. `SyllabusAlignmentEngine.verify` was split, extracting `verification_prompt(chunk,
   candidates)`. Pure refactor; `verify` still builds the same string and the timeout and
   retry count moved to the named constants `VERIFY_TIMEOUT` and `VERIFY_RETRIES`.
2. `LLMClient.generate_content` gained an optional `provider=` argument that pins one
   provider with no fallback, plus a `record_calls()` context manager that collects one
   record per attempt (provider, model, ok, latency, error). Production passes neither,
   so the default chain and its behaviour are unchanged and telemetry costs nothing.

Blockers found and how they were resolved:

- **Evaluation must not touch production data.** `align` does not need a `Lecture` row and
  does not persist mappings; persistence lives in `SyllabusMappingRepository`, which the
  evaluation never calls. Each example additionally runs inside `db.begin_nested()` that
  is always rolled back, so even the embedding flush inside `align` leaves no trace. No
  evaluation course, lecture or mapping row is created.
- **Ground truth cannot hold topic UUIDs.** Confirming a syllabus version mints new UUIDs,
  so a dataset with hardcoded ids would rot. Examples name topics by title selector,
  resolved against the version under evaluation at load time; an unresolvable or ambiguous
  selector fails the run rather than silently dropping a label.
- **Run history needs no migration.** Runs are directories under `evaluation_runs/`, which
  keeps developer artefacts out of a schema that holds student data.

## 2. Files

| File | Purpose |
| --- | --- |
| `app/ai/syllabus/evaluation/dataset.py` | Dataset schema, loading, selector resolution against the live syllabus, statistics |
| `app/ai/syllabus/evaluation/datasets/dbms_v1.json` | The curated Database Systems dataset |
| `app/ai/syllabus/evaluation/runner.py` | `EvaluationEngine`, per-example execution, dry-run estimates, run configuration |
| `app/ai/syllabus/evaluation/metrics.py` | Classification, evidence, retrieval, reliability, agreement and regression metrics |
| `app/ai/syllabus/evaluation/report.py` | Run records, JSON and Markdown reports, provider comparison, run history |
| `app/ai/syllabus/evaluation/cli.py` | `datasets`, `estimate`, `evaluate`, `report`, `runs`, `compare` |
| `app/ai/syllabus/alignment.py` | Prompt extracted, timeout and retry constants named (modified) |
| `app/ai/llm/llm_client.py` | Optional provider pin and call telemetry (modified) |
| `tests/test_syllabus_evaluation.py` | 20 unit tests, no provider calls |

No database migration. No change to any API route, response schema or production default.

## 3. The dataset

`dbms_v1`: 26 hand-authored examples over the confirmed `BCSE302L Database Systems`
version (7 units, 62 topics), 51 explicit labels and about 1,500 implied negatives.

Labels were written by hand against the real syllabus hierarchy and were **not** generated
by Gemini or Groq, which are the systems under test. They were authored by an assistant
rather than a subject-matter teacher, so the eight expectations that are genuinely
arguable carry `human_review: true` and are reported separately; a teacher should review
those before the numbers are quoted anywhere.

Every topic of the version that an example does not label is asserted to be `not_covered`.
That is what makes false positives measurable: a run scores 62 predictions per example,
not just the handful the dataset talks about.

Categories, each chosen to break a different failure mode:

| Category | What it tests |
| --- | --- |
| `positive` | Substantial teaching is recognised |
| `partial` | A topic introduced but left incomplete is not credited in full |
| `negative` | Unrelated lectures earn nothing; no semantic-neighbour false positives |
| `mention` | A passing reference is not teaching |
| `related` | 3NF taught but not BCNF, B+ trees but not hashing, lock modes but not two-phase locking, deadlock detection but not prevention, generalisation but not aggregation |
| `mixed` | Independent judgement per topic in one lecture |
| `terminology` / `paraphrase` | The lost update problem under another name; CAP explained without naming it |
| `prerequisite` / `question` / `example` | Prerequisites, a student's question, and a worked example with no definition are each not full teaching |
| `asr_error` | Speech-recognition noise must not change the verdict |
| `incorrect_content` / `contradictory` | Wrong or self-contradicting teaching is still teaching; the engine judges coverage, not correctness |
| `cross_unit` | An aside about another unit earns a mention, not coverage |
| `overlap` | A definition straddling the 1,800-character chunk boundary |
| `unusable` | Empty, whitespace, very short, and repeated-word transcripts |

## 4. Running it

```powershell
Set-Location M:\Audaxity_backend\academic-ai-backend
. .\.venv\Scripts\Activate.ps1

python -m app.ai.syllabus.evaluation.cli datasets
python -m app.ai.syllabus.evaluation.cli estimate --dataset dbms_v1
python -m app.ai.syllabus.evaluation.cli estimate --dataset dbms_v1 --compare-providers --verbose
```

`estimate` is a dry run: it counts chunks with the production chunker and makes no
provider call. `evaluate` always prints that estimate and asks for confirmation unless
`--yes` is passed, so an expensive run never starts by accident.

```powershell
python -m app.ai.syllabus.evaluation.cli evaluate --dataset dbms_v1 --limit 5
python -m app.ai.syllabus.evaluation.cli evaluate --dataset dbms_v1 --provider groq --delay 30
python -m app.ai.syllabus.evaluation.cli evaluate --dataset dbms_v1 --compare-providers
python -m app.ai.syllabus.evaluation.cli runs
python -m app.ai.syllabus.evaluation.cli report --run-id dbms_v1-groq-final
python -m app.ai.syllabus.evaluation.cli compare --run-a <before> --run-b <after>
```

Useful flags: `--categories related,negative`, `--ids acid_full,locks_not_two_phase`,
`--limit N`, `--course-id` / `--version-id` to pick the syllabus version, `--delay`
seconds between examples (default 2; raise it on a rate-limited key), `--json`.

The course and version default to the one active confirmed syllabus. With several, the
one with the most topics is used and the choice is printed.

## 5. What is measured, and why separately

**Classification** — per-label precision, recall and F1, macro and weighted F1, the full
confusion matrix, and a binary taught/not-taught view. In the binary view, `covered` and
`partially_covered` are positive and `mentioned` and `not_covered` are negative, because
naming a topic is not teaching it. The four labels are never merged in the multi-class
table; the binary convention is restated in every report.

**Evidence** — computed only over positive predictions and independently of whether the
label was right. A span counts as valid when its text actually occurs in the transcript;
anything else is fabricated evidence. Attachment rate, validity rate, fabricated span
count, unsupported positive rate, and overlap precision and recall against the curated
spans are all reported. A confidence score is never treated as proof.

**Retrieval** — recall@k, precision@k, MRR, the share of chunks that produced candidates,
and how many taught topics were never offered to the verifier at all. That last number
separates a retrieval failure from a verification failure: a topic the verifier never saw
cannot have been judged.

**Reliability** — calls, failures, timeouts, attempts and successes by provider, which
provider actually answered, fallback rate, and latency mean/p50/p90/max. Token and cost
figures are deliberately absent: the configured providers do not return usage through this
client, and inventing numbers would be worse than omitting them.

**Failures never become predictions.** An example whose pipeline raised is recorded with
status `error` and excluded from classification, so a timeout can never read as a
confident `not_covered`. An example the engine deliberately refused (empty transcript) is
status `refused`, which the dataset can require as the correct outcome.

Each wrong prediction is attributed to a stage: `retrieval_failure` (taught but never
retrieved), `verification_failure`, `evidence_validation_failure` (positive with no usable
quote), `aggregation_failure`, `provider_failure`, or `dataset_issue` (a label marked for
human review).

## 6. Provider comparison

`--compare-providers` runs the same examples, syllabus version, prompt and schema through
each provider in turn, pinned with no fallback so a provider's own failures are visible
rather than absorbed by the other one. Retrieval is deterministic for a fixed vector and
scope, so candidates repeat across providers; the report states whether they were in fact
identical rather than assuming it. Runs are saved per provider plus a `comparison.json`
with pairwise exact and binary agreement and the specific disagreements.

The comparison does not double production traffic: it runs only over the dataset examples
chosen, never against real lectures, and `--limit` plus `--delay` keep a batch small and
inside rate limits.

## 7. Tests

```powershell
python -m pytest -q tests/test_syllabus_evaluation.py
```

20 unit tests, all with mocked providers: dataset loading and label validation (evidence
that is not in its own transcript is rejected at authoring time), selector resolution and
ambiguity, implied negatives, isolation (savepoint rolled back, nothing committed), that
the production prompt is sent unchanged, that a pinned provider does not fall back,
refusal versus infrastructure failure versus malformed verifier output, classification,
evidence, retrieval and reliability metrics, agreement, regression comparison, run
persistence and report rendering, CLI argument validation, and the dry-run estimate.

No test makes a paid call. The full suite is 109 passed, 6 skipped.

## 8. Hardening pass and baseline findings

The first baseline run (`dbms_v1-groq-final`: 24 of 26 examples evaluated, 2 correctly
refused, 0 failures, 1,488 topic predictions) exposed problems in three different places.
They are listed by where they actually live, because "the score is low" is not by itself
evidence against the alignment algorithm.

### F. Metric and reporting problems (the most serious)

**Accuracy was meaningless and it was the headline.** 1,445 of 1,488 pairs are negatives,
so answering `not_covered` to everything scores about 97%. The baseline's 97.1% accuracy
was therefore no better than the trivial baseline, and on a smaller subset it measured
*below* it. The report now leads with binary precision and recall, prints the
majority-class baseline beside the accuracy, and states the lift.

**Implied negatives were counted as verifier decisions.** In a worked example only 16 of
119 implied negatives were ever retrieved and put to the verifier; the other 103 were
"correct" solely because search never surfaced them. They are now audited separately, and
a `verifier_scored` set reports only pairs the verifier actually saw.

**Failures were attributed to the wrong stage.** A disagreement between `mentioned` and
`not_covered` was filed as `aggregation_failure`, implying an aggregation bug where both
sides in fact agree the topic was not taught. There are now `mention_disagreement` and
`depth_disagreement` categories, marked minor, so the major count reflects only
disagreements about whether a topic reads as taught.

**Provider errors were opaque.** `All providers failed` hid a 429. Each call now records
the provider's own message, HTTP status, limit kind and retry-after.

### B. Retrieval defects (real, and the main source of misses)

Recall@10 was 0.82: four taught topics were never offered to the verifier. Two reproduce
reliably.

- `acid_full` wanted *Introduction to Transaction Processing*. The transcript opens "A
  transaction is a single logical unit of work", but with 62 topics and `top_k` 10 the
  ten nearest neighbours were all ACID and transaction-state topics.
- `cap_unnamed` wanted *Introduction, Need of NoSQL, CAP Theorem*. The transcript
  deliberately never says CAP or NoSQL, and embedding similarity did not bridge it.

These are false negatives the verifier never had a chance to prevent. Raising `top_k`
would likely fix the first and cost more tokens per chunk. That trade-off now has
evidence behind it, and it has deliberately **not** been changed here: tuning a retrieval
parameter to improve a benchmark score is exactly what this suite exists to detect.

### A. Production algorithm defects (two, both false positives)

Both are semantic-neighbour credit in the same example, `norm_3nf_taught`:

- *Relational Model: Candidate Keys, Primary Keys, Foreign Keys* was called
  `partially_covered` on the quote "order line table keyed on order id and product id".
  Using a key inside a normalisation example is not teaching keys.
- *Database Design* was called `partially_covered` on "Today we finish normalisation."

Both quotes are verbatim; both support a neighbouring topic rather than the one credited.
That is what the new relevance check is for: in a worked example, 2 of 5 positive calls
had no quote containing any distinctive word from the topic they were attached to,
despite 100% verbatim validity. The production verifier has **not** been modified. Two
instances in one example is a pattern worth a prompt experiment, but any prompt change
should be proposed, measured against this baseline, and diffed with `compare`.

### C. Evidence defects: none found

Attachment rate 100%, verbatim validity 100%, zero fabricated spans across every run. The
engine did not once invent a quotation. This is the strongest result in the suite.

### D. Dataset and ground-truth problems (mine, not the engine's)

Several "failures" were my labels being wrong or inconsistent:

- I labelled *Boyce Codd Normal Form* `not_covered` in `norm_3nf_taught` because the
  lecture says it will not be taught, but labelled BCNF `mentioned` in
  `bcnf_question_only` for the same kind of name-drop. By the engine's own documented
  definition a name-drop is a mention, so the first label was wrong.
- *Deadlock Handling Techniques* was labelled `not_covered` in a transcript that explains
  choosing a victim and rolling it back, which is a handling technique.

These now surface as `dataset_issue`, and are the reason for the human-review mechanism
below. The labels have deliberately not been rewritten to flatter the engine.

### E. Provider infrastructure

- **Gemini**: every pinned verification call returned `504 DEADLINE_EXCEEDED` at the
  30-second budget (2 of 2 pinned, and 7 of 8 during the earlier realignment). Raising
  the timeout was not assumed to be the fix and is not a new default; `--timeout` makes
  it testable. On the current key Gemini is unusable for verification, and the suite says
  so rather than hiding behind the fallback.
- **Groq**: free-tier **tokens per minute** limit, confirmed from the provider's own
  message. A dense run trips it; 30 seconds between examples completed all 26 examples
  with zero failures.

## 9. What the hardening pass added

| Area | Change |
| --- | --- |
| Error classification | `classify_error` names HTTP status, timeout, rate limit, TPM versus RPM, and the provider's retry-after |
| Backoff | Bounded exponential backoff with jitter that obeys retry-after; never an immediate retry after a rate limit |
| Telemetry | Per attempt: run id, example id, provider, model, start time, duration, timeout applied, outcome, status, error, attempt number, fallback, and real token usage where the provider returns it |
| Cost | Still not reported. Usage is captured for Groq and Gemini, but no pricing table is wired in, and a fabricated cost is worse than none |
| Scoring sets | `all_pairs`, `labelled`, `implied_negative`, `positive_only`, `verifier_scored`, `human_review`, each with its own majority baseline |
| Human review | Unresolved arguable labels are excluded from every definitive set, reported with the model's prediction and evidence, and resolvable through a separate file that never edits the dataset |
| Stage attribution | False negatives split into retrieval versus verification; verifier figures exclude pairs it never saw |
| Evidence | Duplicate spans, too-short spans, a topic-relevance floor, and positives unsupported in substance |
| CLI | `--timeout`, `--max-retries`, `--delay`, `--resume`, explicit skipped and failed reporting |

Nothing in the production alignment path changed in this pass: not the prompt, not
`top_k`, not the chunk size, not a threshold, not the provider default.

### Resolving an arguable label

Create `app/ai/syllabus/evaluation/datasets/resolutions/dbms_v1.json`:

```json
{
  "dataset": "dbms_v1",
  "decisions": [
    {"example": "norm_3nf_taught", "topic": "Functional dependencies",
     "status": "covered", "decided_by": "Course teacher",
     "note": "Partial dependency is defined inside the 2NF explanation."}
  ]
}
```

The next run scores that pair definitively, records `original_status`, `resolved_by` and
the note, and stamps a resolutions digest into the run configuration. The dataset file is
untouched and historical runs are untouched.

### Resuming an interrupted run

```powershell
python -m app.ai.syllabus.evaluation.cli evaluate --dataset dbms_v1 --provider groq --resume dbms_v1-groq-final --delay 30
```

Only examples that previously finished (`ok` or `refused`) are skipped. An example that
failed is retried, never carried forward as `not_covered`.

## 10. Known limitations

- Labels are hand-authored by an assistant, not a subject teacher. Eight expectations are
  flagged `human_review` and should be settled by a teacher before the numbers are quoted.
- Transcripts are synthetic. They are written in lecture register and only use concepts
  present in the real syllabus, but they are not recordings of this course.
- One dataset, one subject, one syllabus version. Nothing here says how the engine behaves
  on a different discipline or a differently structured syllabus.
- Both configured providers are rate limited on the current keys. Gemini times out at the
  30-second verification budget; Groq's free tier enforces a tokens-per-minute cap that a
  dense evaluation trips without `--delay`. Reported latencies therefore measure these
  accounts, not the models at capacity.
- Retrieval relevance uses the dataset's positive labels. Recall@k is only defined for
  examples that have at least one taught topic.
- Persistence (`save_mappings`) is exercised by the existing test suite, not by this
  evaluation, which deliberately writes nothing.
- The engine judges coverage, not correctness. The `incorrect_content` example documents
  that a confidently wrong explanation still counts as teaching.
- The topic-relevance check is lexical overlap against the topic title, not a judgement of
  meaning. It flags quotes worth a human look; it does not prove a verdict wrong.
- A full dataset run has not been executed against the hardened reporting. The numbers in
  section 8 come from the pre-hardening baseline plus a two-example hardened run, so the
  segmented figures should be regenerated before they are quoted as the project baseline.
- Gemini has not been measured at a longer timeout. `--timeout` exists for that
  experiment; nobody has run it yet, so "Gemini is unusable" is a statement about the
  30-second budget on this key, not about the model.
- `tests/test_rag_pipeline.py` installs a stub `sentence_transformers` into `sys.modules`
  at import time so it never loads the real model. When collection order lets that stub
  win, the opt-in pgvector evaluation test cannot run real retrieval and skips with that
  reason rather than passing vacuously. It passes when run on its own or alongside the
  other evaluation modules.
