"""Metrics for syllabus alignment evaluation.

Everything here is a pure function over (expected, predicted) records, so the numbers
can be unit tested without a database or a provider. Three families are kept apart on
purpose:

* classification — did the engine assign the right coverage status?
* evidence — does a positive prediction quote real transcript text?
* retrieval — did the candidate search even offer the topic to the verifier?

A topic can be classified correctly for the wrong reason, so these are never merged
into one score. An infrastructure failure is not a prediction and is excluded from
classification counts, never silently recorded as not_covered.
"""
import re
import unicodedata
from collections import Counter
from statistics import mean

from app.ai.syllabus.alignment import STATUS_RANK

LABELS = ("covered", "partially_covered", "mentioned", "not_covered")
# Binary view: a teacher is told something was taught. "mentioned" is NOT teaching, so
# it sits on the negative side; this is stated in the report rather than left implicit.
POSITIVE_LABELS = ("covered", "partially_covered")
NEGATIVE_LABELS = ("mentioned", "not_covered")


def normalize(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def is_positive(label: str) -> bool:
    return label in POSITIVE_LABELS


def confusion_matrix(pairs) -> dict[str, dict[str, int]]:
    """matrix[expected][predicted] = count."""
    matrix = {expected: dict.fromkeys(LABELS, 0) for expected in LABELS}
    for expected, predicted in pairs:
        matrix[expected][predicted] += 1
    return matrix


def _rates(true_positive, false_positive, false_negative):
    precision = true_positive / (true_positive + false_positive) if true_positive + false_positive else None
    recall = true_positive / (true_positive + false_negative) if true_positive + false_negative else None
    if precision and recall:
        f1 = 2 * precision * recall / (precision + recall)
    else:
        f1 = 0.0 if (precision is not None or recall is not None) else None
    return {"precision": precision, "recall": recall, "f1": f1,
            "true_positive": true_positive, "false_positive": false_positive,
            "false_negative": false_negative}


def per_label(pairs) -> dict[str, dict]:
    matrix = confusion_matrix(pairs)
    support = {label: sum(matrix[label].values()) for label in LABELS}
    result = {}
    for label in LABELS:
        true_positive = matrix[label][label]
        false_positive = sum(matrix[other][label] for other in LABELS if other != label)
        false_negative = support[label] - true_positive
        result[label] = {**_rates(true_positive, false_positive, false_negative),
                         "support": support[label]}
    return result


def classification_metrics(pairs) -> dict:
    """Multi-class metrics plus the binary taught/not-taught view that teachers see."""
    pairs = list(pairs)
    total = len(pairs)
    if not total:
        return {"total": 0}
    labels = per_label(pairs)
    weighted = [labels[label] for label in LABELS if labels[label]["support"]]
    accuracy = sum(expected == predicted for expected, predicted in pairs) / total

    binary = [(is_positive(expected), is_positive(predicted)) for expected, predicted in pairs]
    true_positive = sum(expected and predicted for expected, predicted in binary)
    false_positive = sum(not expected and predicted for expected, predicted in binary)
    false_negative = sum(expected and not predicted for expected, predicted in binary)
    true_negative = sum(not expected and not predicted for expected, predicted in binary)
    # Ranking error: how far the predicted status sits from the expected one.
    distance = [abs(STATUS_RANK[expected] - STATUS_RANK[predicted])
                for expected, predicted in pairs]
    return {
        "total": total,
        "accuracy": accuracy,
        "macro_f1": mean([labels[label]["f1"] or 0.0 for label in LABELS
                          if labels[label]["support"]]) if weighted else None,
        "weighted_f1": (sum((labels[label]["f1"] or 0.0) * labels[label]["support"]
                            for label in LABELS) / total) if weighted else None,
        "mean_status_distance": mean(distance),
        "exact_label_matches": sum(expected == predicted for expected, predicted in pairs),
        "per_label": labels,
        "confusion_matrix": confusion_matrix(pairs),
        "binary": {
            **_rates(true_positive, false_positive, false_negative),
            "true_negative": true_negative,
            "accuracy": (true_positive + true_negative) / total,
            "false_positive_rate": (false_positive / (false_positive + true_negative)
                                    if false_positive + true_negative else None),
            "false_negative_rate": (false_negative / (false_negative + true_positive)
                                    if false_negative + true_positive else None),
            "positive_labels": list(POSITIVE_LABELS),
            "negative_labels": list(NEGATIVE_LABELS),
        },
    }


def span_overlap(predicted: str, expected: str) -> float:
    """Token overlap of a predicted evidence span against an expected one."""
    first, second = set(re.findall(r"\w+", normalize(predicted))), set(
        re.findall(r"\w+", normalize(expected)))
    if not first or not second:
        return 0.0
    return len(first & second) / len(first | second)


MIN_EVIDENCE_WORDS = 4


def topic_terms(title: str) -> set[str]:
    """Content words of a topic title, used to test whether a quote is about that topic."""
    stop = {"and", "of", "the", "in", "for", "to", "on", "a", "an", "based", "using",
            "with", "its", "their", "techniques", "concepts", "introduction", "model",
            "models", "systems", "system", "management", "database", "databases", "data"}
    return {word for word in re.findall(r"\w+", normalize(title))
            if len(word) > 2 and word not in stop}


def evidence_relevance(span: str, title: str) -> float:
    """Share of the topic's distinctive words that the quote actually contains.

    A verbatim quote that never touches the topic's own vocabulary is weak support,
    even though it is a real sentence from the transcript.
    """
    terms = topic_terms(title)
    if not terms:
        return 1.0
    words = set(re.findall(r"\w+", normalize(span)))
    return len(terms & words) / len(terms)


def evidence_quality(records, relevance_floor: float = 0.2) -> dict:
    """Judge whether evidence supports its own topic, not merely that it exists.

    Existence is already covered by `evidence_metrics`. This adds the checks that a
    valid quotation can still fail: it may repeat across overlapping chunks, be too
    short to carry meaning, or belong to a neighbouring topic.
    """
    positives = [record for record in records if is_positive(record["predicted"])]
    spans = [(record, span) for record in positives for span in record["evidence"]]
    duplicates = 0
    short = []
    irrelevant = []
    relevances = []
    for record in positives:
        seen = set()
        for span in record["evidence"]:
            key = normalize(span["text"])
            if key in seen:
                duplicates += 1
            seen.add(key)
            if len(key.split()) < MIN_EVIDENCE_WORDS:
                short.append({"topic": record.get("topic_title"), "text": span["text"]})
            score = evidence_relevance(span["text"], record.get("topic_title") or "")
            relevances.append(score)
            if score < relevance_floor:
                irrelevant.append({"topic": record.get("topic_title"),
                                   "text": span["text"][:120], "relevance": round(score, 3)})
    # A positive call whose every quote misses the topic's vocabulary is unsupported in
    # substance, even though each quote is genuinely in the transcript.
    unsupported_in_substance = [
        record for record in positives
        if record["evidence"] and all(
            evidence_relevance(span["text"], record.get("topic_title") or "") < relevance_floor
            for span in record["evidence"])
    ]
    return {
        "positive_predictions": len(positives),
        "evidence_spans": len(spans),
        "duplicate_spans": duplicates,
        "duplicate_rate": duplicates / len(spans) if spans else None,
        "short_spans": len(short),
        "short_examples": short[:10],
        "mean_topic_relevance": round(mean(relevances), 3) if relevances else None,
        "spans_below_relevance_floor": len(irrelevant),
        "relevance_floor": relevance_floor,
        "irrelevant_examples": irrelevant[:10],
        "positives_unsupported_in_substance": len(unsupported_in_substance),
        "note": "Relevance is a lexical overlap check against the topic title, not a "
                "judgement of meaning. It flags quotes worth a human look; it does not "
                "by itself prove the verdict wrong.",
    }


def evidence_metrics(records) -> dict:
    """Judge the evidence behind positive predictions, independently of the label.

    A record is one predicted topic: {predicted, transcript, evidence, expected_evidence}.
    Evidence is valid only when its text really occurs in the transcript, which is what
    separates a quotation from an invention.
    """
    positives = [record for record in records if is_positive(record["predicted"])]
    attached = [record for record in positives if record["evidence"]]
    spans = [span for record in positives for span in record["evidence"]]
    valid_spans = [span for record in positives for span in record["evidence"]
                   if normalize(span["text"]) in normalize(record["transcript"])]
    unsupported = [record for record in positives if not record["evidence"]]
    matched = overlaps = 0
    expected_total = recalled = 0
    for record in positives:
        expected = record.get("expected_evidence") or []
        expected_total += len(expected)
        for span in record["evidence"]:
            best = max((span_overlap(span["text"], item) for item in expected), default=0.0)
            matched += best >= 0.99
            overlaps += best >= 0.5
        for item in expected:
            recalled += any(span_overlap(span["text"], item) >= 0.5
                            for span in record["evidence"])
    return {
        "positive_predictions": len(positives),
        "with_evidence": len(attached),
        "attachment_rate": len(attached) / len(positives) if positives else None,
        "unsupported_positive_rate": len(unsupported) / len(positives) if positives else None,
        "evidence_spans": len(spans),
        "valid_spans": len(valid_spans),
        # A span that cannot be found in the transcript is fabricated evidence.
        "validity_rate": len(valid_spans) / len(spans) if spans else None,
        "fabricated_spans": len(spans) - len(valid_spans),
        "spans_matching_expected": matched,
        "spans_overlapping_expected": overlaps,
        "span_precision": overlaps / len(spans) if spans else None,
        "expected_spans": expected_total,
        "expected_spans_recalled": recalled,
        "span_recall": recalled / expected_total if expected_total else None,
        "timestamped_spans": sum(span.get("start_time") is not None for span in spans),
    }


def retrieval_metrics(records, top_k: int) -> dict:
    """Did candidate search put the right topics in front of the verifier?

    A record is one example: {retrieved: [topic_id], relevant: [topic_id], chunks: int,
    chunks_with_candidates: int}. Relevance is the dataset's own positive labels, so a
    topic that was never retrieved cannot have been judged, and that is a retrieval
    failure rather than a verification failure.
    """
    records = list(records)
    recall_values, precision_values, reciprocal = [], [], []
    missed, chunks, with_candidates = [], 0, 0
    for record in records:
        relevant = set(record["relevant"])
        retrieved = list(record["retrieved"])
        chunks += record.get("chunks", 0)
        with_candidates += record.get("chunks_with_candidates", 0)
        if relevant:
            found = relevant & set(retrieved)
            recall_values.append(len(found) / len(relevant))
            missed.extend(relevant - set(retrieved))
            ranks = [index for index, topic in enumerate(retrieved, 1) if topic in relevant]
            reciprocal.append(1 / min(ranks) if ranks else 0.0)
        if retrieved:
            precision_values.append(len(relevant & set(retrieved)) / len(retrieved))
    return {
        "examples": len(records),
        "chunks": chunks,
        "chunks_with_candidates": with_candidates,
        "candidate_rate": with_candidates / chunks if chunks else None,
        "top_k": top_k,
        "recall_at_k": mean(recall_values) if recall_values else None,
        "precision_at_k": mean(precision_values) if precision_values else None,
        "mean_reciprocal_rank": mean(reciprocal) if reciprocal else None,
        "relevant_topics_missed": len(missed),
        "examples_with_relevant_topics": len(recall_values),
    }


def reliability_metrics(calls, runs) -> dict:
    """Provider behaviour, from the call records the LLM client emitted.

    `runs` is one record per example: {status, provider_used, error}. Infrastructure
    failures stay visible here instead of becoming negative predictions.
    """
    calls, runs = list(calls), list(runs)
    attempts = Counter(call["provider"] for call in calls)
    failures = Counter(call["provider"] for call in calls if not call["ok"])
    successes = Counter(call["provider"] for call in calls if call["ok"])
    latencies = [call["latency_ms"] for call in calls if call["ok"]]
    timeouts = [call for call in calls if call["error"] and re.search(
        r"deadline|timeout|timed out|504", call["error"], re.I)]
    served = Counter(run["provider_used"] for run in runs if run.get("provider_used"))
    fell_back = sum(1 for run in runs if run.get("fell_back"))
    ordered = sorted(latencies)

    def percentile(fraction):
        if not ordered:
            return None
        return ordered[min(len(ordered) - 1, int(fraction * len(ordered)))]

    return {
        "examples": len(runs),
        "succeeded": sum(run["status"] == "ok" for run in runs),
        "refused": sum(run["status"] == "refused" for run in runs),
        "infrastructure_failures": sum(run["status"] == "error" for run in runs),
        "calls": len(calls),
        "call_failures": sum(not call["ok"] for call in calls),
        "timeouts": len(timeouts),
        "attempts_by_provider": dict(attempts),
        "successes_by_provider": dict(successes),
        "failures_by_provider": dict(failures),
        "served_by_provider": dict(served),
        "examples_using_fallback": fell_back,
        "fallback_rate": fell_back / len(runs) if runs else None,
        "latency_ms": {
            "mean": round(mean(latencies), 1) if latencies else None,
            "p50": percentile(0.5), "p90": percentile(0.9), "max": max(ordered, default=None),
        },
        # Token and cost figures are deliberately absent: the configured providers do not
        # return usage through this client, and inventing them would be worse than nothing.
        "token_usage": None,
    }


def agreement(first: dict[tuple, str], second: dict[tuple, str]) -> dict:
    """How often two providers gave the same verdict on the same (example, topic)."""
    shared = sorted(set(first) & set(second))
    same = sum(first[key] == second[key] for key in shared)
    same_binary = sum(is_positive(first[key]) == is_positive(second[key]) for key in shared)
    disagreements = [
        {"example": key[0], "topic": str(key[1]), "a": first[key], "b": second[key]}
        for key in shared if first[key] != second[key]
    ]
    return {
        "compared": len(shared),
        "only_in_a": len(set(first) - set(second)),
        "only_in_b": len(set(second) - set(first)),
        "exact_agreement": same / len(shared) if shared else None,
        "binary_agreement": same_binary / len(shared) if shared else None,
        "disagreements": disagreements,
    }


def compare_runs(before: dict, after: dict) -> dict:
    """Regression view over two runs of the same dataset."""
    def predictions(run):
        return {(row["example"], row["topic_id"]): row for row in run.get("predictions", [])}

    first, second = predictions(before), predictions(after)
    shared = sorted(set(first) & set(second))
    improved, regressed, new_false_positive, new_false_negative = [], [], [], []
    for key in shared:
        was, now = first[key], second[key]
        if was["predicted"] == now["predicted"]:
            continue
        was_right = was["predicted"] == was["expected"]
        now_right = now["predicted"] == now["expected"]
        row = {"example": key[0], "topic": now.get("topic_title") or str(key[1]),
               "expected": now["expected"], "before": was["predicted"], "after": now["predicted"]}
        if now_right and not was_right:
            improved.append(row)
        elif was_right and not now_right:
            regressed.append(row)
        if is_positive(now["predicted"]) and not is_positive(now["expected"]) \
                and not is_positive(was["predicted"]):
            new_false_positive.append(row)
        if is_positive(now["expected"]) and not is_positive(now["predicted"]) \
                and is_positive(was["predicted"]):
            new_false_negative.append(row)

    def delta(path):
        one, two = before, after
        for key in path:
            one, two = (one or {}).get(key), (two or {}).get(key)
        if isinstance(one, (int, float)) and isinstance(two, (int, float)):
            return {"before": one, "after": two, "change": round(two - one, 4)}
        return {"before": one, "after": two, "change": None}

    return {
        "run_a": before.get("run_id"), "run_b": after.get("run_id"),
        "dataset_match": before.get("dataset_digest") == after.get("dataset_digest"),
        "compared_predictions": len(shared),
        "improved": improved, "regressed": regressed,
        "new_false_positives": new_false_positive,
        "new_false_negatives": new_false_negative,
        "accuracy": delta(("metrics", "classification", "accuracy")),
        "macro_f1": delta(("metrics", "classification", "macro_f1")),
        "binary_false_positive_rate": delta(
            ("metrics", "classification", "binary", "false_positive_rate")),
        "evidence_validity_rate": delta(("metrics", "evidence", "validity_rate")),
        "unsupported_positive_rate": delta(("metrics", "evidence", "unsupported_positive_rate")),
        "retrieval_recall_at_k": delta(("metrics", "retrieval", "recall_at_k")),
        "infrastructure_failures": delta(("metrics", "reliability", "infrastructure_failures")),
        "fallback_rate": delta(("metrics", "reliability", "fallback_rate")),
    }
