"""Assemble, store and render syllabus alignment evaluation runs.

Runs are kept as files rather than database rows: they are a developer artefact, they
must survive a database reset, and storing them needs no migration against a schema
that holds student data. Each run is a directory under `evaluation_runs/`.
"""
import json
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from app.ai.syllabus.evaluation.metrics import (
    LABELS, agreement, classification_metrics, compare_runs, evidence_metrics,
    evidence_quality, is_positive, reliability_metrics, retrieval_metrics,
)
from app.ai.syllabus.evaluation.segments import (
    implied_negative_audit, mention_as_class, segment_metrics, stage_metrics,
)
from app.ai.syllabus.evaluation.runner import DEFAULT_PROVIDER, ExampleResult, prediction_rows

RUN_DIR = Path("evaluation_runs")
FAILURE_CATEGORIES = (
    "retrieval_failure", "verification_failure", "evidence_validation_failure",
    "mention_disagreement", "depth_disagreement", "provider_failure", "dataset_issue",
)
# Only a disagreement about whether a topic was taught at all misleads a teacher.
MAJOR_FAILURES = frozenset({"retrieval_failure", "verification_failure",
                            "evidence_validation_failure"})


def classify_failure(row: dict, result: ExampleResult) -> str:
    """Name the stage that produced a wrong prediction, so fixes land in the right place."""
    if result.status == "error":
        return "provider_failure"
    if row["human_review"]:
        return "dataset_issue"
    expected_positive, predicted_positive = is_positive(row["expected"]), is_positive(row["predicted"])
    if expected_positive and not row["retrieved"]:
        # The verifier never saw this topic, so it could not have credited it.
        return "retrieval_failure"
    if predicted_positive and not row["evidence"]:
        return "evidence_validation_failure"
    if predicted_positive and row["needs_review"]:
        return "evidence_validation_failure"
    if expected_positive != predicted_positive:
        return "verification_failure"
    if expected_positive and predicted_positive:
        # covered against partially_covered: both say taught, they differ on how much.
        return "depth_disagreement"
    # mentioned against not_covered: both say the topic was not taught.
    return "mention_disagreement"


def build_run(run_id: str, configuration: dict, results: list[ExampleResult], index) -> dict:
    """Turn raw results into a run record with every metric family computed separately."""
    rows, failures, reliability_rows, retrieval_rows = [], [], [], []
    evidence_records, kept = [], []
    for result in results:
        example_rows = prediction_rows(result, index)
        rows.extend(example_rows)
        reliability_rows.append({
            "example": result.example.id, "status": result.status,
            "provider_used": (result.providers_used or [None])[0],
            "fell_back": result.fell_back, "error": result.error,
        })
        if result.status != "ok":
            # Not predictions: excluded from classification so a timeout never reads as
            # a confident not_covered.
            continue
        relevant = [topic_id for topic_id, item in result.example.labelled.items()
                    if is_positive(item.status)]
        retrieval_rows.append({
            "retrieved": result.retrieved, "relevant": relevant,
            "chunks": result.chunks, "chunks_with_candidates": result.chunks_with_candidates,
        })
        for row in example_rows:
            kept.append(row)
            evidence_records.append({
                "predicted": row["predicted"], "transcript": result.example.transcript,
                "evidence": row["evidence"], "expected_evidence": row["expected_evidence"],
                "topic_title": row["topic_title"],
            })
            if row["expected"] != row["predicted"]:
                failures.append({
                    **{key: row[key] for key in (
                        "example", "category", "difficulty", "topic_title", "unit_title",
                        "expected", "predicted", "confidence", "needs_review", "retrieved",
                        "rationale", "human_review", "explanation")},
                    "topic_id": str(row["topic_id"]),
                    "evidence": [span["text"] for span in row["evidence"]],
                    "expected_evidence": row["expected_evidence"],
                    "failure": (stage := classify_failure(row, result)),
                    "severity": "major" if stage in MAJOR_FAILURES else "minor",
                })
    pairs = [(row["expected"], row["predicted"]) for row in kept]
    by_category: dict[str, dict] = {}
    for row in kept:
        by_category.setdefault(row["category"], {"pairs": []})["pairs"].append(
            (row["expected"], row["predicted"]))
    calls = [call for result in results for call in result.calls]
    stored = [row for row in kept if row["labelled"] or row["expected"] != row["predicted"]]
    return {
        "run_id": run_id,
        "created_at": datetime.now(UTC).isoformat(),
        "configuration": configuration,
        "dataset_digest": configuration.get("dataset_digest"),
        "totals": {
            "examples": len(results),
            "succeeded": sum(result.status == "ok" for result in results),
            "refused": sum(result.status == "refused" for result in results),
            "failed": sum(result.status == "error" for result in results),
            "topic_predictions": len(kept),
            "labelled_predictions": sum(row["labelled"] for row in kept),
            "duration_ms": round(sum(result.duration_ms for result in results), 1),
        },
        "metrics": {
            "classification": classification_metrics(pairs),
            # Accuracy over all pairs is dominated by implied negatives, so the segmented
            # view and the trivial baseline sit beside it rather than under it.
            "segments": segment_metrics(kept),
            "mention_as_class": mention_as_class(kept),
            "stages": stage_metrics(kept),
            "implied_negatives": implied_negative_audit(kept),
            "evidence": evidence_metrics(evidence_records),
            "evidence_quality": evidence_quality(evidence_records),
            "retrieval": retrieval_metrics(
                retrieval_rows, configuration.get("top_k")),
            "reliability": reliability_metrics(calls, reliability_rows),
            "by_category": {
                name: classification_metrics(item["pairs"])
                for name, item in sorted(by_category.items())
            },
        },
        "human_review": [
            {**{key: row[key] for key in (
                "example", "topic_title", "expected", "predicted", "confidence",
                "rationale", "explanation")},
             "topic_id": str(row["topic_id"]),
             "evidence": [span["text"] for span in row["evidence"]],
             "agrees_with_label": row["expected"] == row["predicted"]}
            for row in kept if row["human_review"]
        ],
        "failures": failures,
        "examples": [
            {"example": result.example.id, "category": result.example.category,
             "status": result.status, "error": result.error, "chunks": result.chunks,
             "chunks_with_candidates": result.chunks_with_candidates,
             "unverified_chunks": result.unverified_chunks,
             "duration_ms": result.duration_ms,
             "providers_used": result.providers_used, "fell_back": result.fell_back,
             "retrieved": [str(topic_id) for topic_id in result.retrieved],
             "calls": [{"provider": call["provider"], "ok": call["ok"],
                        "latency_ms": call["latency_ms"], "error": call["error"]}
                       for call in result.calls],
             "provider_errors": sorted({call["error"] for call in result.calls
                                        if call["error"]}),
             "expects_failure": result.example.expects_failure,
             "behaved_as_expected": (result.status == "refused")
             if result.example.expects_failure == "value_error" else result.status == "ok"}
            for result in results
        ],
        # Stored rows: every labelled topic plus every mispredicted one. Correct
        # predictions on unlabelled topics are counted in the metrics above but not
        # repeated here, which keeps a run file readable.
        "predictions": [{**row, "topic_id": str(row["topic_id"]),
                         "evidence": [span["text"] for span in row["evidence"]]}
                        for row in stored],
    }


def provider_comparison(runs: dict[str, dict]) -> dict:
    """Compare provider runs on identical examples, topics and retrieval candidates."""
    verdicts = {
        provider: {(row["example"], row["topic_id"]): row["predicted"]
                   for row in run["predictions"]}
        for provider, run in runs.items()
    }
    names = sorted(runs)
    pairs = {}
    for first in range(len(names)):
        for second in range(first + 1, len(names)):
            left, right = names[first], names[second]
            pairs[f"{left}_vs_{right}"] = agreement(verdicts[left], verdicts[right])
    retrieval = {
        provider: [sorted(str(topic) for topic in row["retrieved"])
                   for row in sorted(run["examples"], key=lambda item: item["example"])]
        for provider, run in runs.items()
    }
    identical = len({json.dumps(value) for value in retrieval.values()}) <= 1
    return {
        "providers": names,
        "identical_candidates": identical,
        "per_provider": {
            provider: {
                "classification": run["metrics"]["classification"],
                "evidence": run["metrics"]["evidence"],
                "reliability": run["metrics"]["reliability"],
                "totals": run["totals"],
            } for provider, run in runs.items()
        },
        "agreement": pairs,
    }


def save_run(run: dict, extra: dict | None = None) -> Path:
    directory = RUN_DIR / run["run_id"]
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "run.json").write_text(
        json.dumps(run, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    (directory / "report.md").write_text(render_markdown(run, extra), encoding="utf-8")
    if extra:
        (directory / "comparison.json").write_text(
            json.dumps(extra, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    return directory


def load_run(run_id: str) -> dict:
    path = RUN_DIR / run_id / "run.json"
    if not path.is_file():
        raise FileNotFoundError(f"No evaluation run {run_id!r} under {RUN_DIR}")
    return json.loads(path.read_text(encoding="utf-8"))


def list_runs() -> list[dict]:
    runs = []
    for path in sorted(RUN_DIR.glob("*/run.json")):
        try:
            run = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        runs.append({
            "run_id": run.get("run_id"), "created_at": run.get("created_at"),
            "dataset": run.get("configuration", {}).get("dataset"),
            "providers": run.get("configuration", {}).get("providers"),
            "examples": run.get("totals", {}).get("examples"),
            "accuracy": run.get("metrics", {}).get("classification", {}).get("accuracy"),
        })
    return sorted(runs, key=lambda item: item["created_at"] or "", reverse=True)


def percent(value, digits=1):
    return "n/a" if value is None else f"{100 * value:.{digits}f}%"


def number(value, digits=3):
    return "n/a" if value is None else f"{value:.{digits}f}"


def render_markdown(run: dict, extra: dict | None = None) -> str:
    configuration = run["configuration"]
    classification = run["metrics"]["classification"]
    evidence = run["metrics"]["evidence"]
    retrieval = run["metrics"]["retrieval"]
    reliability = run["metrics"]["reliability"]
    binary = classification.get("binary", {})
    segments = run["metrics"].get("segments", {})
    headline = segments.get("headline", {})
    stages = run["metrics"].get("stages", {})
    quality = run["metrics"].get("evidence_quality", {})
    implied = run["metrics"].get("implied_negatives", {})
    lines = [
        f"# Syllabus alignment evaluation — {run['run_id']}", "",
        f"Dataset `{configuration.get('dataset')}` v{configuration.get('dataset_version')} "
        f"(digest `{configuration.get('dataset_digest')}`), "
        f"{configuration.get('syllabus_topics')} syllabus topics, "
        f"providers {', '.join(configuration.get('providers', []))}.", "",
        "## Executive summary", "",
        f"- Examples: {run['totals']['examples']} "
        f"({run['totals']['succeeded']} evaluated, {run['totals']['refused']} correctly "
        f"refused, {run['totals']['failed']} infrastructure failures)",
        f"- Topic predictions scored: {classification.get('total', 0)} "
        f"across {configuration.get('syllabus_topics')} topics per example",
        "",
        "**Read the binary precision, not the accuracy.** Almost every pair in this "
        "benchmark is a negative, so an engine that answered `not_covered` to everything "
        f"would score {percent(headline.get('majority_baseline_accuracy'))} accuracy. "
        f"This run scored {percent(headline.get('accuracy'))}, a lift of "
        f"{number(headline.get('accuracy_lift_over_baseline'), 4)}.", "",
        f"- **Of the topics this run called taught, {percent(headline.get('binary_precision'))} "
        f"really were** ({headline.get('false_positives')} false positives)",
        f"- **Of the topics that were taught, it found {percent(headline.get('binary_recall'))}** "
        f"({headline.get('false_negatives')} missed)",
        f"- Macro F1 {number(headline.get('macro_f1'))} "
        f"· weighted F1 {number(classification.get('weighted_f1'))}",
        f"- Excluded from scoring as unresolved human-review labels: "
        f"{headline.get('human_review_excluded')} pairs",
        f"- Taught vs not taught: precision {number(binary.get('precision'))}, "
        f"recall {number(binary.get('recall'))}, F1 {number(binary.get('f1'))}",
        f"- False positive rate: {percent(binary.get('false_positive_rate'), 2)} "
        f"({binary.get('false_positive')} topics credited that the dataset says were not taught)",
        f"- False negative rate: {percent(binary.get('false_negative_rate'), 2)} "
        f"({binary.get('false_negative')} taught topics missed)",
        f"- Evidence: {percent(evidence.get('validity_rate'))} of quoted spans occur in the "
        f"transcript; {evidence.get('fabricated_spans')} fabricated; "
        f"{percent(evidence.get('unsupported_positive_rate'))} of positive calls carried no evidence",
        f"- Retrieval: recall@{retrieval.get('top_k')} {number(retrieval.get('recall_at_k'))}, "
        f"MRR {number(retrieval.get('mean_reciprocal_rank'))}, "
        f"{retrieval.get('relevant_topics_missed')} taught topics never retrieved",
        f"- Providers: {reliability.get('calls')} calls, "
        f"{reliability.get('call_failures')} failed ({reliability.get('timeouts')} timeouts), "
        f"fallback used on {percent(reliability.get('fallback_rate'))} of examples", "",
        "A correct `not_covered` counts as much as a correct `covered`: the false positive "
        "rate above is the number that decides whether a coverage dashboard can be trusted.",
        "", "## Binary convention", "",
        f"Positive = {', '.join(binary.get('positive_labels', []))}. "
        f"Negative = {', '.join(binary.get('negative_labels', []))}. "
        "`mentioned` sits on the negative side because naming a topic is not teaching it; "
        "the multi-class table below keeps all four labels distinct.", "",
        "## Classification", "", "| Label | Precision | Recall | F1 | Support |",
        "| --- | --- | --- | --- | --- |",
    ]
    for label in LABELS:
        row = classification.get("per_label", {}).get(label, {})
        lines.append(f"| `{label}` | {number(row.get('precision'))} | {number(row.get('recall'))} "
                     f"| {number(row.get('f1'))} | {row.get('support', 0)} |")
    lines.extend(["", "### Confusion matrix", "",
                  "Rows are the curated label, columns the prediction.", "",
                  "| expected \\ predicted | " + " | ".join(f"`{label}`" for label in LABELS) + " |",
                  "| --- " * (len(LABELS) + 1) + "|"])
    matrix = classification.get("confusion_matrix", {})
    for expected in LABELS:
        row = matrix.get(expected, {})
        lines.append(f"| `{expected}` | " + " | ".join(str(row.get(p, 0)) for p in LABELS) + " |")

    lines.extend(["", "### Scoring sets", "",
                  "Each set answers a different question. Unresolved human-review labels "
                  "are excluded from all of them.", "",
                  "| Set | Pairs | Accuracy | Majority baseline | Macro F1 | Binary precision |",
                  "| --- | --- | --- | --- | --- | --- |"])
    for name in ("all_pairs", "labelled", "implied_negative", "positive_only",
                 "verifier_scored", "human_review"):
        item = segments.get(name)
        if not item:
            continue
        metrics = item["metrics"]
        lines.append(
            f"| `{name}` | {item['pairs']} | {percent(metrics.get('accuracy'))} | "
            f"{percent(item['majority_baseline'].get('accuracy'))} | "
            f"{number(metrics.get('macro_f1'))} | "
            f"{number(metrics.get('binary', {}).get('precision'))} |")

    lines.extend(["", "### Where errors came from", "",
                  f"- Taught pairs: {stages.get('taught_pairs')}",
                  f"- Retrieval found {stages.get('retrieval', {}).get('taught_and_retrieved')} "
                  f"of them (recall {number(stages.get('retrieval', {}).get('retrieval_recall'))}); "
                  f"{stages.get('retrieval', {}).get('taught_never_retrieved')} were never "
                  f"offered to the verifier",
                  f"- Of the taught pairs retrieval did surface, the verifier credited "
                  f"{percent(stages.get('verification', {}).get('recall_on_retrieved_taught'))}",
                  f"- False negatives attributable to retrieval: "
                  f"{stages.get('attribution', {}).get('false_negatives_from_retrieval')}; "
                  f"to verification: "
                  f"{stages.get('attribution', {}).get('false_negatives_from_verification')}",
                  f"- Examples with a topic retrieval never surfaced: "
                  f"{', '.join(stages.get('retrieval', {}).get('missed_examples', [])) or 'none'}",
                  "",
                  "### Implied negatives", "",
                  f"{implied.get('implied_negatives')} pairs are asserted `not_covered` "
                  f"because the dataset does not label them. Only "
                  f"{implied.get('offered_to_verifier')} "
                  f"({percent(implied.get('share_actually_judged'))}) were actually put to "
                  f"the verifier; the remaining {implied.get('never_retrieved')} were "
                  f"decided by retrieval alone and are not evidence about the verifier.",
                  "", "### By dataset category", "",
                  "| Category | Predictions | Accuracy | Macro F1 | False positives |",
                  "| --- | --- | --- | --- | --- |"])
    for name, item in run["metrics"]["by_category"].items():
        lines.append(f"| {name} | {item.get('total', 0)} | {percent(item.get('accuracy'))} | "
                     f"{number(item.get('macro_f1'))} | "
                     f"{item.get('binary', {}).get('false_positive', 0)} |")

    lines.extend(["", "## Evidence quality", "",
                  "Measured only on positive predictions, independently of whether the label "
                  "was right. A confident status with no quotable transcript span is an "
                  "evidence failure.", "",
                  f"- Positive predictions: {evidence.get('positive_predictions')}",
                  f"- Carried evidence: {evidence.get('with_evidence')} "
                  f"({percent(evidence.get('attachment_rate'))})",
                  f"- Spans quoted: {evidence.get('evidence_spans')}, "
                  f"valid against the transcript: {evidence.get('valid_spans')}",
                  f"- Fabricated spans: {evidence.get('fabricated_spans')}",
                  f"- Span overlap with curated evidence: "
                  f"precision {number(evidence.get('span_precision'))}, "
                  f"recall {number(evidence.get('span_recall'))}",
                  f"- Spans carrying timestamps: {evidence.get('timestamped_spans')}",
                  "",
                  "A quote being real is not the same as it supporting the topic it was "
                  "attached to, so these checks go further:", "",
                  f"- Duplicate spans (often chunk overlap): {quality.get('duplicate_spans')} "
                  f"({percent(quality.get('duplicate_rate'))})",
                  f"- Spans shorter than {quality.get('relevance_floor') and ''}"
                  f"a usable phrase: {quality.get('short_spans')}",
                  f"- Mean lexical overlap with the topic title: "
                  f"{number(quality.get('mean_topic_relevance'))}",
                  f"- Spans below the relevance floor "
                  f"({quality.get('relevance_floor')}): "
                  f"{quality.get('spans_below_relevance_floor')}",
                  f"- Positive calls whose every quote misses the topic's vocabulary: "
                  f"**{quality.get('positives_unsupported_in_substance')}**",
                  f"- {quality.get('note', '')}", "",
                  "## Retrieval", "",
                  f"- Chunks: {retrieval.get('chunks')}, with candidates: "
                  f"{retrieval.get('chunks_with_candidates')} "
                  f"({percent(retrieval.get('candidate_rate'))})",
                  f"- Recall@{retrieval.get('top_k')}: {number(retrieval.get('recall_at_k'))} "
                  f"· Precision@{retrieval.get('top_k')}: {number(retrieval.get('precision_at_k'))}",
                  f"- Mean reciprocal rank: {number(retrieval.get('mean_reciprocal_rank'))}",
                  f"- Taught topics never offered to the verifier: "
                  f"{retrieval.get('relevant_topics_missed')}", "",
                  "## Reliability", "",
                  f"- Pipeline runs: {reliability.get('succeeded')} ok, "
                  f"{reliability.get('refused')} refused, "
                  f"{reliability.get('infrastructure_failures')} failed",
                  f"- Calls: {reliability.get('calls')} "
                  f"({reliability.get('call_failures')} failures, "
                  f"{reliability.get('timeouts')} timeouts)",
                  f"- Attempts by provider: {reliability.get('attempts_by_provider')}",
                  f"- Answered by provider: {reliability.get('served_by_provider')}",
                  f"- Failures by provider: {reliability.get('failures_by_provider')}",
                  f"- Latency ms: mean {reliability.get('latency_ms', {}).get('mean')}, "
                  f"p50 {reliability.get('latency_ms', {}).get('p50')}, "
                  f"p90 {reliability.get('latency_ms', {}).get('p90')}, "
                  f"max {reliability.get('latency_ms', {}).get('max')}",
                  "- Token and cost figures: not reported, because the configured providers "
                  "do not return usage through this client.", ""])

    lines.extend(["## Failure analysis", ""])
    if not run["failures"]:
        lines.append("Every scored prediction matched its curated label.")
    else:
        counts: dict[str, int] = {}
        for failure in run["failures"]:
            counts[failure["failure"]] = counts.get(failure["failure"], 0) + 1
        major = sum(1 for failure in run["failures"]
                    if failure.get("severity") == "major")
        lines.extend([
            f"{major} of {len(run['failures'])} disagreements are major, meaning they "
            "change whether a topic reads as taught. The rest differ only on mention "
            "level or teaching depth.", "",
            "| Stage | Count |", "| --- | --- |",
            *[f"| {name} | {count}  |" for name, count in sorted(counts.items())], "",
            "| Example | Topic | Expected | Predicted | Retrieved | Stage | Evidence |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ])
        for failure in run["failures"][:60]:
            quoted = "; ".join(failure["evidence"])[:90].replace("|", "/") or "—"
            lines.append(
                f"| `{failure['example']}` | {failure['topic_title'][:46]} | "
                f"`{failure['expected']}` | `{failure['predicted']}` | "
                f"{'yes' if failure['retrieved'] else 'no'} | {failure['failure']} | {quoted} |")
        if len(run["failures"]) > 60:
            lines.append(f"\n{len(run['failures']) - 60} further rows are in `run.json`.")

    lines.extend(["", "## Example outcomes", "",
                  "| Example | Category | Status | Chunks | Unverified | Provider | As expected |",
                  "| --- | --- | --- | --- | --- | --- | --- |"])
    for item in run["examples"]:
        lines.append(
            f"| `{item['example']}` | {item['category']} | {item['status']} | "
            f"{item['chunks']} | {item['unverified_chunks']} | "
            f"{', '.join(item['providers_used']) or '—'} | "
            f"{'yes' if item['behaved_as_expected'] else 'no'} |")

    if extra and extra.get("providers"):
        lines.extend(["", "## Provider comparison", "",
                      f"Retrieval candidates identical across providers: "
                      f"**{'yes' if extra.get('identical_candidates') else 'no'}**", "",
                      "| Provider | Accuracy | Macro F1 | False positives | Evidence validity | "
                      "Calls | Failures | Mean ms |", "| --- | --- | --- | --- | --- | --- | --- | --- |"])
        for provider, item in extra["per_provider"].items():
            classification = item["classification"]
            lines.append(
                f"| {provider} | {percent(classification.get('accuracy'))} | "
                f"{number(classification.get('macro_f1'))} | "
                f"{classification.get('binary', {}).get('false_positive', 0)} | "
                f"{percent(item['evidence'].get('validity_rate'))} | "
                f"{item['reliability'].get('calls')} | "
                f"{item['reliability'].get('call_failures')} | "
                f"{item['reliability'].get('latency_ms', {}).get('mean')} |")
        for name, item in extra["agreement"].items():
            lines.extend(["", f"**{name}** — compared {item['compared']} predictions, "
                              f"exact agreement {percent(item['exact_agreement'])}, "
                              f"taught/not-taught agreement {percent(item['binary_agreement'])}."])
            for row in item["disagreements"][:20]:
                lines.append(f"- `{row['example']}` · {row['a']} vs {row['b']}")
    lines.append("")
    return "\n".join(lines)


def render_comparison(before: dict, after: dict) -> tuple[dict, str]:
    result = compare_runs(before, after)
    lines = [
        f"# Regression comparison — {result['run_a']} → {result['run_b']}", "",
        f"Same dataset: **{'yes' if result['dataset_match'] else 'no'}**. "
        f"Compared {result['compared_predictions']} predictions.", "",
        "| Metric | Before | After | Change |", "| --- | --- | --- | --- |",
    ]
    for label, key in (
        ("Accuracy", "accuracy"), ("Macro F1", "macro_f1"),
        ("False positive rate", "binary_false_positive_rate"),
        ("Evidence validity", "evidence_validity_rate"),
        ("Unsupported positives", "unsupported_positive_rate"),
        ("Retrieval recall@k", "retrieval_recall_at_k"),
        ("Infrastructure failures", "infrastructure_failures"),
        ("Fallback rate", "fallback_rate"),
    ):
        item = result[key]
        lines.append(f"| {label} | {number(item['before'])} | {number(item['after'])} | "
                     f"{number(item['change'])} |")
    for title, key in (("Improvements", "improved"), ("Regressions", "regressed"),
                       ("New false positives", "new_false_positives"),
                       ("New false negatives", "new_false_negatives")):
        rows = result[key]
        lines.extend(["", f"## {title} ({len(rows)})", ""])
        if not rows:
            lines.append("None.")
            continue
        lines.extend(["| Example | Topic | Expected | Before | After |",
                      "| --- | --- | --- | --- | --- |"])
        for row in rows[:40]:
            lines.append(f"| `{row['example']}` | {row['topic'][:46]} | `{row['expected']}` | "
                         f"`{row['before']}` | `{row['after']}` |")
    lines.append("")
    return result, "\n".join(lines)
