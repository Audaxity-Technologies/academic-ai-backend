"""Regression tests for provider reliability and benchmark integrity.

Everything here uses mocked providers. The point of these tests is that an
infrastructure problem never becomes a classification label, and that an imbalanced
benchmark cannot flatter the engine.
"""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.ai.llm import llm_client as client_module
from app.ai.llm.llm_client import (
    LLMClient, backoff_delay, call_context, classify_error, record_calls, usage_from,
)
from app.ai.syllabus.evaluation import cli, report
from app.ai.syllabus.evaluation.dataset import (
    Dataset, Example, Expectation, Resolution, Resolutions, resolve_dataset,
)
from app.ai.syllabus.evaluation.metrics import agreement, evidence_quality, evidence_relevance
from app.ai.syllabus.evaluation.segments import (
    implied_negative_audit, majority_baseline, mention_as_class, segment_metrics, stage_metrics,
)

GROQ_TPM = ("RateLimitError: Error code: 429 - {'error': {'message': 'Rate limit reached for "
            "model `openai/gpt-oss-120b` in organization `org_x` service tier `on_demand` on "
            "tokens per minute (TPM): Limit 6000, Used 5900. Please try again in 2.5s.'}}")
GROQ_RPM = ("Error code: 429 - rate limit reached on requests per minute (RPM): "
            "Limit 30. Please try again in 500ms.")
GEMINI_504 = ("ServerError: 504 DEADLINE_EXCEEDED. {'error': {'code': 504, 'message': "
              "'Deadline expired before operation could complete.'}}")


# --- provider failure classification -----------------------------------------------

def test_gemini_timeout_is_recognised_as_a_timeout_not_a_rate_limit():
    detail = classify_error(Exception(GEMINI_504))
    assert detail["timed_out"] is True
    assert detail["rate_limited"] is False
    assert detail["http_status"] == 504
    assert detail["limit_kind"] is None
    assert detail["retry_after_seconds"] is None
    # The original provider text is preserved, not replaced by a generic message.
    assert "DEADLINE_EXCEEDED" in detail["error"]


def test_groq_tpm_and_rpm_limits_are_distinguished():
    tpm = classify_error(Exception(GROQ_TPM))
    assert (tpm["rate_limited"], tpm["limit_kind"], tpm["http_status"]) == (True, "TPM", 429)
    assert tpm["retry_after_seconds"] == 2.5
    assert tpm["timed_out"] is False
    rpm = classify_error(Exception(GROQ_RPM))
    assert (rpm["rate_limited"], rpm["limit_kind"]) == (True, "RPM")
    assert rpm["retry_after_seconds"] == 0.5


def test_malformed_response_is_not_a_provider_failure():
    detail = classify_error(ValueError("Input should be a valid dictionary"))
    assert detail["rate_limited"] is False and detail["timed_out"] is False
    assert detail["http_status"] is None
    assert detail["error_type"] == "ValueError"


def test_backoff_obeys_retry_after_is_bounded_and_jittered():
    delays = {backoff_delay(0, 2.0, 2.5) for _ in range(20)}
    assert all(2.5 <= value <= 3.0 for value in delays)
    assert len(delays) > 1, "retry-after waits must carry jitter"
    # Exponential growth, capped, never zero.
    assert all(0 < backoff_delay(attempt, 2.0, None) <= 60 for attempt in range(10))
    assert backoff_delay(20, 2.0, None) <= 60
    assert backoff_delay(0, 2.0, 600) == 60.0


def test_token_usage_is_read_not_invented():
    assert usage_from(None, ("a", "b", "c")) is None
    assert usage_from(SimpleNamespace(), ("a", "b", "c")) is None
    usage = usage_from(SimpleNamespace(prompt_tokens=10, completion_tokens=4, total_tokens=None),
                       ("prompt_tokens", "completion_tokens", "total_tokens"))
    assert usage == {"prompt_tokens": 10, "completion_tokens": 4, "total_tokens": 14}


# --- retry, fallback and telemetry --------------------------------------------------

def build_client(monkeypatch, gemini=None, groq=None):
    client = LLMClient.__new__(LLMClient)
    client.primary_provider, client.fallback_providers = "gemini", ["groq"]
    client.groq_client = client.gemini_client = client.ollama_client = object()
    client.models = {"gemini": "gemini-model", "groq": "groq-model", "ollama": "o"}
    client._last_usage = None
    monkeypatch.setattr(client_module.time, "sleep", lambda _: None)

    def gemini_call(self, *args, **kwargs):
        if gemini is None:
            raise RuntimeError(GEMINI_504)
        return gemini

    def groq_call(self, *args, **kwargs):
        if isinstance(groq, Exception):
            raise groq
        if groq is None:
            raise RuntimeError(GROQ_TPM)
        self._last_usage = {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}
        return groq

    monkeypatch.setattr(LLMClient, "_call_gemini", gemini_call)
    monkeypatch.setattr(LLMClient, "_call_groq", groq_call)
    return client


def test_fallback_records_both_providers_and_the_winner(monkeypatch):
    client = build_client(monkeypatch, groq={"ok": True})
    with record_calls() as calls, call_context(run_id="r1", example_id="e1"):
        assert client.generate_content("p", max_retries=1, request_timeout=30) == {"ok": True}
    assert [(call["provider"], call["ok"]) for call in calls] == [("gemini", False), ("groq", True)]
    failure, success = calls
    assert failure["timed_out"] is True and failure["http_status"] == 504
    assert failure["usage"] is None
    assert success["usage"]["total_tokens"] == 120
    assert success["model"] == "groq-model"
    # Every record is traceable to the example that caused it.
    assert all(call["run_id"] == "r1" and call["example_id"] == "e1" for call in calls)
    assert all(call["timeout_seconds"] == 30 for call in calls)


def test_rate_limited_requests_retry_a_bounded_number_of_times(monkeypatch):
    client = build_client(monkeypatch)
    waits = []
    monkeypatch.setattr(client_module.time, "sleep", waits.append)
    with record_calls() as calls:
        with pytest.raises(Exception, match="All providers failed"):
            client.generate_content("p", max_retries=3, request_timeout=30, provider="groq")
    # Three attempts, two waits between them, and no fourth attempt.
    assert [call["attempt"] for call in calls] == [1, 2, 3]
    assert all(call["limit_kind"] == "TPM" for call in calls)
    assert len(waits) == 2
    # The provider asked for 2.5s and was obeyed rather than retried immediately.
    assert all(wait >= 2.5 for wait in waits)


def test_a_pinned_provider_never_falls_back(monkeypatch):
    client = build_client(monkeypatch, groq={"ok": True})
    with record_calls() as calls:
        with pytest.raises(Exception, match="All providers failed"):
            client.generate_content("p", max_retries=1, provider="gemini")
    assert {call["provider"] for call in calls} == {"gemini"}


# --- provider comparison honesty ----------------------------------------------------

def test_comparison_with_no_comparable_examples_reports_unavailable():
    result = agreement({}, {("a", "t1"): "covered"})
    assert result["compared"] == 0
    assert result["exact_agreement"] is None
    assert result["binary_agreement"] is None
    assert result["only_in_b"] == 1
    assert result["disagreements"] == []


def test_comparison_uses_only_the_shared_successful_subset():
    gemini = {("a", "t1"): "covered", ("a", "t2"): "not_covered"}
    groq = {("a", "t1"): "mentioned", ("b", "t1"): "covered"}
    result = agreement(gemini, groq)
    assert result["compared"] == 1
    assert result["only_in_a"] == 1 and result["only_in_b"] == 1
    assert result["exact_agreement"] == 0.0


def test_provider_comparison_reports_sample_size_in_markdown(monkeypatch, tmp_path):
    monkeypatch.setattr(report, "RUN_DIR", tmp_path)
    failed = {"run_id": "gemini-run", "configuration": {"providers": ["gemini"]},
              "totals": empty_totals(2, 0, 0, 2),
              "metrics": empty_metrics(calls=2, failures=2),
              "predictions": [], "examples": [], "failures": []}
    ok = {**failed, "run_id": "groq-run", "configuration": {"providers": ["groq"]},
          "totals": empty_totals(2, 2, 0, 0),
          "metrics": empty_metrics(calls=2, failures=0),
          "predictions": [{"example": "a", "topic_id": "t1", "predicted": "covered"}]}
    comparison = report.provider_comparison({"gemini": failed, "groq": ok})
    pair = comparison["agreement"]["gemini_vs_groq"]
    assert pair["compared"] == 0 and pair["exact_agreement"] is None
    markdown = report.render_markdown(ok, comparison)
    assert "compared 0 predictions" in markdown


# --- benchmark integrity -------------------------------------------------------------

def empty_totals(examples=0, succeeded=0, refused=0, failed=0):
    return {"examples": examples, "succeeded": succeeded, "refused": refused,
            "failed": failed, "topic_predictions": 0, "labelled_predictions": 0,
            "duration_ms": 0.0}


def empty_metrics(calls=0, failures=0):
    """The metric shape build_run always produces, with nothing measured."""
    return {
        "classification": {}, "evidence": {}, "evidence_quality": {}, "retrieval": {},
        "segments": {"headline": {}}, "mention_as_class": {}, "stages": {},
        "implied_negatives": {}, "by_category": {},
        "reliability": {"calls": calls, "call_failures": failures, "timeouts": failures,
                        "latency_ms": {"mean": None, "p50": None, "p90": None, "max": None}},
    }


def row(example="e", topic="t", expected="not_covered", predicted="not_covered",
        labelled=False, human_review=False, retrieved=True, evidence=(), needs_review=False):
    return {"example": example, "topic_id": topic, "topic_title": topic,
            "expected": expected, "predicted": predicted, "labelled": labelled,
            "human_review": human_review, "retrieved": retrieved,
            "evidence": [{"text": item} for item in evidence], "needs_review": needs_review,
            "category": "positive", "difficulty": "easy"}


def test_majority_baseline_exposes_an_imbalanced_benchmark():
    rows = [row(topic=f"t{index}") for index in range(97)]
    rows += [row(topic=f"p{index}", expected="covered", labelled=True) for index in range(3)]
    baseline = majority_baseline([(item["expected"], item["predicted"]) for item in rows])
    assert baseline["label"] == "not_covered"
    assert baseline["accuracy"] == pytest.approx(0.97)
    segments = segment_metrics(rows)
    # Predicting not_covered for everything scores 97% and earns no lift.
    assert segments["headline"]["accuracy"] == pytest.approx(0.97)
    assert segments["headline"]["accuracy_lift_over_baseline"] == pytest.approx(0.0)
    assert segments["headline"]["binary_recall"] == 0.0


def test_scoring_sets_are_reported_separately():
    rows = [
        row(topic="labelled_hit", expected="covered", predicted="covered", labelled=True),
        row(topic="implied", expected="not_covered", predicted="covered"),
        row(topic="arguable", expected="mentioned", predicted="covered",
            labelled=True, human_review=True),
        row(topic="unseen", expected="covered", predicted="not_covered", retrieved=False,
            labelled=True),
    ]
    segments = segment_metrics(rows)
    assert segments["labelled"]["pairs"] == 2
    assert segments["implied_negative"]["pairs"] == 1
    assert segments["positive_only"]["pairs"] == 2
    assert segments["verifier_scored"]["pairs"] == 2
    # The arguable label is excluded from every definitive set and reported on its own.
    assert segments["human_review"]["pairs"] == 1
    assert segments["all_pairs"]["pairs"] == 3
    assert segments["headline"]["human_review_excluded"] == 1


def test_human_review_labels_can_be_resolved_without_touching_the_dataset():
    data = Dataset(
        name="review_fixture", version="1", subject="s", curated_by="hand", notes="n",
        examples=[Example(id="exa", category="positive", difficulty="easy",
                          transcript="Atomicity means all or nothing.",
                          description="An arguable label.",
                          expectations=[Expectation(
                              topic="ACID", status="mentioned", human_review=True,
                              rationale="Arguable between mentioned and covered.")])])
    topic = SimpleNamespace(id=__import__("uuid").uuid4(), title="ACID", position=0,
                            parent=None, embedding=None,
                            unit=SimpleNamespace(title="U", unit_number=1))
    index = SimpleNamespace(topics=[topic], by_id={topic.id: topic},
                            resolve=lambda selector, unit: topic)

    unresolved = resolve_dataset(data, index)[0].labelled[topic.id]
    assert unresolved.human_review is True and unresolved.status == "mentioned"
    assert unresolved.resolved_by is None

    decisions = Resolutions(dataset="review_fixture", decisions=[Resolution(
        example="exa", topic="ACID", status="covered", decided_by="Teacher",
        note="Atomicity is defined outright.")])
    settled = resolve_dataset(data, index, resolutions=decisions)[0].labelled[topic.id]
    assert settled.status == "covered"
    assert settled.human_review is False
    assert settled.original_status == "mentioned"
    assert settled.resolved_by == "Teacher"
    # The dataset object itself still holds the original label.
    assert data.examples[0].expectations[0].status == "mentioned"


def test_implied_negatives_separate_judged_from_never_asked():
    rows = [
        row(topic="judged", retrieved=True),
        row(topic="judged_wrong", retrieved=True, predicted="covered"),
        row(topic="never_seen", retrieved=False),
        row(topic="labelled", labelled=True, expected="covered", predicted="covered"),
    ]
    audit = implied_negative_audit(rows)
    assert audit["implied_negatives"] == 3
    assert audit["offered_to_verifier"] == 2
    assert audit["never_retrieved"] == 1
    assert audit["credited_as_taught"] == 1
    assert audit["rejected_by_verifier"] == 1
    assert audit["share_actually_judged"] == pytest.approx(2 / 3)


def test_retrieval_failures_are_not_charged_to_the_verifier():
    rows = [
        row(topic="missed", expected="covered", predicted="not_covered", retrieved=False,
            labelled=True),
        row(topic="rejected", expected="covered", predicted="not_covered", retrieved=True,
            labelled=True),
        row(topic="found", expected="covered", predicted="covered", retrieved=True,
            labelled=True, evidence=["quote"]),
    ]
    stages = stage_metrics(rows)
    assert stages["taught_pairs"] == 3
    assert stages["retrieval"]["taught_never_retrieved"] == 1
    assert stages["retrieval"]["retrieval_recall"] == pytest.approx(2 / 3)
    assert stages["attribution"]["false_negatives_from_retrieval"] == 1
    assert stages["attribution"]["false_negatives_from_verification"] == 1
    # The never-retrieved pair is excluded from the verifier's own figures.
    assert stages["verification"]["pairs_seen_by_verifier"] == 2
    assert stages["verification"]["recall_on_retrieved_taught"] == pytest.approx(0.5)


def test_mention_convention_is_reported_both_ways():
    rows = [
        row(topic="a", expected="mentioned", predicted="mentioned", labelled=True),
        row(topic="b", expected="mentioned", predicted="covered", labelled=True),
        row(topic="c", expected="not_covered", predicted="mentioned"),
    ]
    alternative = mention_as_class(rows)
    assert alternative["expected_mentions"] == 2
    assert alternative["predicted_mentions"] == 2
    assert alternative["correct_mentions"] == 1
    assert alternative["mention_recall"] == pytest.approx(0.5)
    assert alternative["mention_precision"] == pytest.approx(0.5)
    assert "negative" in alternative["convention"]
    segments = segment_metrics(rows)
    # In the binary view a mention stays on the negative side.
    assert segments["all_pairs"]["metrics"]["binary"]["negative_labels"] == [
        "mentioned", "not_covered"]


# --- evidence quality ----------------------------------------------------------------

def test_duplicate_and_irrelevant_evidence_are_flagged():
    records = [
        {"predicted": "covered", "topic_title": "Two-Phase Locking Protocol",
         "transcript": "t", "expected_evidence": [],
         "evidence": [{"text": "the growing phase acquires locks"},
                      {"text": "The growing  phase acquires locks"}]},
        {"predicted": "covered", "topic_title": "Shadow Paging Algorithm",
         "transcript": "t", "expected_evidence": [],
         "evidence": [{"text": "we talked about transactions earlier"}]},
        {"predicted": "covered", "topic_title": "Normalization", "transcript": "t",
         "expected_evidence": [], "evidence": [{"text": "ok"}]},
    ]
    quality = evidence_quality(records)
    # The same sentence twice, differing only in whitespace, is one piece of evidence.
    assert quality["duplicate_spans"] == 1
    assert quality["short_spans"] == 1
    # A real quote that never touches the topic's vocabulary is weak support.
    assert quality["positives_unsupported_in_substance"] >= 1
    assert quality["spans_below_relevance_floor"] >= 1
    assert evidence_relevance("the growing phase acquires locks", "Two-Phase Locking Protocol") > 0
    assert evidence_relevance("entirely unrelated words", "Shadow Paging Algorithm") == 0.0


def test_evidence_relevance_ignores_generic_title_words():
    # "Database", "systems" and "concepts" are too generic to prove topical support.
    assert evidence_relevance("database systems concepts",
                              "Database Systems Concepts and Architecture") == 0.0
    assert evidence_relevance("the three schema architecture separates levels",
                              "Three-Schema Architecture") == pytest.approx(1.0)


# --- failure attribution and resumable runs -------------------------------------------

def test_mention_level_disagreement_is_minor_not_an_aggregation_failure():
    result = SimpleNamespace(status="ok")
    minor = report.classify_failure(
        row(expected="not_covered", predicted="mentioned", evidence=["q"]), result)
    assert minor == "mention_disagreement"
    assert minor not in report.MAJOR_FAILURES
    depth = report.classify_failure(
        row(expected="covered", predicted="partially_covered", evidence=["q"]), result)
    assert depth == "depth_disagreement" and depth not in report.MAJOR_FAILURES
    major = report.classify_failure(
        row(expected="not_covered", predicted="covered", evidence=["q"]), result)
    assert major == "verification_failure" and major in report.MAJOR_FAILURES
    unseen = report.classify_failure(
        row(expected="covered", predicted="not_covered", retrieved=False), result)
    assert unseen == "retrieval_failure" and unseen in report.MAJOR_FAILURES
    # A provider failure is never attributed to the algorithm.
    assert report.classify_failure(row(), SimpleNamespace(status="error")) == "provider_failure"


def test_resume_skips_only_examples_that_already_finished(monkeypatch, tmp_path):
    monkeypatch.setattr(report, "RUN_DIR", tmp_path)
    monkeypatch.setattr(cli, "load_run", report.load_run)
    report.save_run({"run_id": "earlier", "configuration": {}, "totals": empty_totals(3, 1, 1, 1),
                     "metrics": empty_metrics(), "failures": [], "predictions": [],
                     "examples": [
            {"example": "done", "status": "ok", "category": "positive", "chunks": 1,
             "chunks_with_candidates": 1, "unverified_chunks": 0, "duration_ms": 1.0,
             "providers_used": ["groq"], "fell_back": False, "expects_failure": "none",
             "behaved_as_expected": True, "error": None},
            {"example": "refused", "status": "refused", "category": "unusable", "chunks": 0,
             "chunks_with_candidates": 0, "unverified_chunks": 0, "duration_ms": 1.0,
             "providers_used": [], "fell_back": False, "expects_failure": "value_error",
             "behaved_as_expected": True, "error": None},
            {"example": "crashed", "status": "error", "category": "positive", "chunks": 1,
             "chunks_with_candidates": 1, "unverified_chunks": 0, "duration_ms": 1.0,
             "providers_used": [], "fell_back": False, "expects_failure": "none",
             "behaved_as_expected": False, "error": "RateLimitError"},
        ]})
    done = cli.completed_examples("earlier")
    # A crashed example must be retried, never left silently as not_covered.
    assert done == {"done", "refused"}
    with pytest.raises(Exception):
        cli.completed_examples("missing-run")


def test_cli_rejects_unsafe_retry_and_timeout_values():
    for argv in (["evaluate", "--max-retries", "0"], ["evaluate", "--max-retries", "9"],
                 ["evaluate", "--timeout", "0"], ["evaluate", "--timeout", "600"],
                 ["evaluate", "--delay", "-1"]):
        with pytest.raises(SystemExit):
            cli.main(argv)
