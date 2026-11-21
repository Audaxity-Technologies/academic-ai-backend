"""Honest scoring sets for an imbalanced benchmark.

The dataset labels about 51 topic-example pairs explicitly and asserts that roughly
1,500 others are not covered. On that distribution an engine that answered
`not_covered` to everything would score about 97% accuracy, so a single headline
accuracy says almost nothing. These helpers split the pairs into sets that each answer
a different question, and compute the trivial baseline so a score can be read against
something.

They also separate what retrieval decided from what the verifier decided. A topic the
verifier was never shown cannot be a verifier success or failure, and counting it as one
flatters the verifier.
"""
from app.ai.syllabus.evaluation.metrics import (
    LABELS, classification_metrics, confusion_matrix, is_positive,
)

# A pair the verifier never saw, because retrieval did not surface the topic for any
# chunk. Its prediction is not_covered by construction, not by judgement.
NOT_RETRIEVED = "not_retrieved"


def majority_baseline(pairs) -> dict:
    """What a model that always answers the commonest label would score."""
    pairs = list(pairs)
    if not pairs:
        return {"label": None, "accuracy": None}
    counts = {label: 0 for label in LABELS}
    for expected, _ in pairs:
        counts[expected] += 1
    label = max(counts, key=counts.get)
    return {
        "label": label,
        "accuracy": counts[label] / len(pairs),
        "support": counts[label],
        "total": len(pairs),
        "note": "An engine that predicted this label for every pair would score this "
                "accuracy without understanding anything.",
    }


def split_rows(rows):
    """Group scored pairs into the sets that are worth reporting separately."""
    rows = [row for row in rows if row.get("scored", True)]
    definitive = [row for row in rows if not row["human_review"]]
    return {
        # Everything the engine was asked about, including the implied negatives.
        "all_pairs": definitive,
        # Only the pairs a human wrote a label for.
        "labelled": [row for row in definitive if row["labelled"]],
        # Topics the dataset never mentions, asserted not_covered.
        "implied_negative": [row for row in definitive if not row["labelled"]],
        # Pairs whose curated label is some form of teaching.
        "positive_only": [row for row in definitive if is_positive(row["expected"])],
        # Pairs the verifier actually saw. The rest were decided by retrieval.
        "verifier_scored": [row for row in definitive if row["retrieved"]],
        # Arguable labels, excluded from every set above.
        "human_review": [row for row in rows if row["human_review"]],
    }


def segment_metrics(rows) -> dict:
    """Classification metrics per scoring set, each with its own trivial baseline."""
    segments = {}
    for name, subset in split_rows(rows).items():
        pairs = [(row["expected"], row["predicted"]) for row in subset]
        segments[name] = {
            "pairs": len(pairs),
            "metrics": classification_metrics(pairs),
            "majority_baseline": majority_baseline(pairs),
        }
    primary = segments["all_pairs"]["metrics"]
    baseline = segments["all_pairs"]["majority_baseline"]
    lift = None
    if primary.get("accuracy") is not None and baseline.get("accuracy") is not None:
        lift = round(primary["accuracy"] - baseline["accuracy"], 4)
    segments["headline"] = {
        # Accuracy is near meaningless here; these are the numbers to read.
        "binary_precision": primary.get("binary", {}).get("precision"),
        "binary_recall": primary.get("binary", {}).get("recall"),
        "binary_f1": primary.get("binary", {}).get("f1"),
        "false_positives": primary.get("binary", {}).get("false_positive"),
        "false_negatives": primary.get("binary", {}).get("false_negative"),
        "macro_f1": primary.get("macro_f1"),
        "accuracy": primary.get("accuracy"),
        "majority_baseline_accuracy": baseline.get("accuracy"),
        "accuracy_lift_over_baseline": lift,
        "human_review_excluded": segments["human_review"]["pairs"],
    }
    return segments


def mention_as_class(rows) -> dict:
    """The same pairs scored with `mentioned` as its own class, not as a negative.

    The default binary convention counts a mention as not-taught. Reporting the
    alternative keeps the convention visible instead of silently decided.
    """
    subset = [row for row in rows if row.get("scored", True) and not row["human_review"]]
    three = []
    for row in subset:
        if row["expected"] == "mentioned" or row["predicted"] == "mentioned":
            three.append((row["expected"], row["predicted"]))
    mentions = [row for row in subset if row["expected"] == "mentioned"]
    predicted_mentions = [row for row in subset if row["predicted"] == "mentioned"]
    correct = sum(row["predicted"] == "mentioned" for row in mentions)
    return {
        "expected_mentions": len(mentions),
        "predicted_mentions": len(predicted_mentions),
        "correct_mentions": correct,
        "mention_precision": correct / len(predicted_mentions) if predicted_mentions else None,
        "mention_recall": correct / len(mentions) if mentions else None,
        "pairs_touching_mentioned": len(three),
        "confusion": confusion_matrix(three) if three else {},
        "convention": "In the primary binary view `mentioned` is negative, because naming "
                      "a topic is not teaching it. This section reports it as its own class.",
    }


def stage_metrics(rows) -> dict:
    """Attribute outcomes to retrieval, verification, evidence and aggregation.

    This answers the question a single accuracy cannot: when the engine missed a taught
    topic, was it because search never offered it, or because the verifier rejected it?
    """
    rows = [row for row in rows if row.get("scored", True) and not row["human_review"]]
    taught = [row for row in rows if is_positive(row["expected"])]
    retrieved_taught = [row for row in taught if row["retrieved"]]
    missed_by_retrieval = [row for row in taught if not row["retrieved"]]
    verifier_pairs = [row for row in rows if row["retrieved"]]
    verifier_positive = [row for row in verifier_pairs if is_positive(row["predicted"])]
    correct_on_retrieved = sum(row["expected"] == row["predicted"] for row in verifier_pairs)
    # A positive verdict with no usable quote never reached the mapping as positive.
    unsupported = [row for row in verifier_positive if not row["evidence"]]
    return {
        "taught_pairs": len(taught),
        "retrieval": {
            "taught_and_retrieved": len(retrieved_taught),
            "taught_never_retrieved": len(missed_by_retrieval),
            "retrieval_recall": len(retrieved_taught) / len(taught) if taught else None,
            "missed_examples": sorted({row["example"] for row in missed_by_retrieval}),
        },
        "verification": {
            "pairs_seen_by_verifier": len(verifier_pairs),
            "exact_accuracy_on_retrieved": (correct_on_retrieved / len(verifier_pairs)
                                            if verifier_pairs else None),
            "recall_on_retrieved_taught": (
                sum(is_positive(row["predicted"]) for row in retrieved_taught)
                / len(retrieved_taught) if retrieved_taught else None),
            "false_positives_on_retrieved": sum(
                is_positive(row["predicted"]) and not is_positive(row["expected"])
                for row in verifier_pairs),
        },
        "evidence": {
            "positive_verdicts": len(verifier_positive),
            "without_usable_evidence": len(unsupported),
        },
        "attribution": {
            "false_negatives_from_retrieval": len(missed_by_retrieval),
            "false_negatives_from_verification": sum(
                not is_positive(row["predicted"]) for row in retrieved_taught),
        },
        "note": "Pairs the verifier never saw are excluded from the verification figures, "
                "so retrieval misses are not charged to the verifier.",
    }


def implied_negative_audit(rows) -> dict:
    """Check that implied negatives are decisions, not artefacts of never being asked."""
    implied = [row for row in rows
               if row.get("scored", True) and not row["human_review"] and not row["labelled"]]
    retrieved = [row for row in implied if row["retrieved"]]
    credited = [row for row in retrieved if is_positive(row["predicted"])]
    return {
        "implied_negatives": len(implied),
        "offered_to_verifier": len(retrieved),
        "never_retrieved": len(implied) - len(retrieved),
        "share_actually_judged": len(retrieved) / len(implied) if implied else None,
        "rejected_by_verifier": len(retrieved) - len(credited),
        "credited_as_taught": len(credited),
        "caution": "A topic that was never retrieved is not evidence that the verifier "
                   "rejected it. Only the offered share tests the verifier; the rest tests "
                   "retrieval, and both are reported separately above.",
    }
