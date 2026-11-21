"""Unit tests for the syllabus alignment evaluation suite. No provider is ever called."""
import json
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.ai.syllabus import alignment
from app.ai.syllabus.alignment import Verification
from app.ai.syllabus.evaluation import cli, dataset as dataset_module, report, runner
from app.ai.syllabus.evaluation.dataset import (
    Dataset, DatasetError, Example, Expectation, SyllabusIndex, dataset_statistics,
    load_dataset, resolve_dataset,
)
from app.ai.syllabus.evaluation.metrics import (
    agreement, classification_metrics, compare_runs, evidence_metrics, reliability_metrics,
    retrieval_metrics, span_overlap,
)
from app.ai.syllabus.evaluation.runner import EvaluationEngine, estimate_cost, run_example

TRANSCRIPT = ("A transaction is a logical unit of work. Atomicity means all or nothing. "
              "We will cover locking another day.")


def topic(title, unit="Transactions", embedding=True):
    return SimpleNamespace(
        id=uuid4(), title=title, description=None, position=0, parent=None,
        embedding=[0.1] * 384 if embedding else None,
        unit=SimpleNamespace(title=unit, unit_number=5),
    )


def make_index(topics):
    index = SyllabusIndex.__new__(SyllabusIndex)
    index.topics = topics
    index.by_id = {item.id: item for item in topics}
    return index


def simple_dataset(**overrides):
    return Dataset(
        name="unit_test", version="1.0.0", subject="Testing", curated_by="hand",
        notes="fixture", examples=[Example(
            id="acid", category="positive", difficulty="easy", transcript=TRANSCRIPT,
            description="Teaches atomicity and names locking only.",
            expectations=[
                Expectation(topic="ACID", status="covered",
                            evidence=["Atomicity means all or nothing"],
                            rationale="Atomicity is defined outright."),
                Expectation(topic="Locking", status="mentioned",
                            evidence=["We will cover locking another day"],
                            rationale="Named and deferred."),
            ])], **overrides)


# --- dataset and ground truth ------------------------------------------------------

def test_shipped_dataset_loads_and_is_internally_consistent():
    data = load_dataset("dbms_v1")
    assert data.name == "dbms_v1" and len(data.examples) >= 20
    assert len(data.digest) == 16
    categories = {example.category for example in data.examples}
    # The brief's hard cases must all be represented.
    assert {"positive", "partial", "negative", "mention", "related", "mixed",
            "unusable", "terminology", "overlap"} <= categories
    for example in data.examples:
        for expectation in example.expectations:
            for span in expectation.evidence:
                assert span in example.transcript


def test_label_validation_rejects_impossible_ground_truth():
    with pytest.raises(ValidationError, match="not in its own transcript"):
        Example(id="bad", category="positive", difficulty="easy", transcript="Short text.",
                description="Evidence that is not present.",
                expectations=[Expectation(topic="ACID", status="covered",
                                          evidence=["never said this"],
                                          rationale="Impossible evidence span.")])
    with pytest.raises(ValidationError, match="cannot carry supporting evidence"):
        Expectation(topic="ACID", status="not_covered", evidence=["Atomicity means"],
                    rationale="A negative label cannot cite evidence.")
    with pytest.raises(ValidationError, match="labels .* twice"):
        Example(id="dupe", category="positive", difficulty="easy", transcript="Atomicity.",
                description="Same topic labelled twice.",
                expectations=[
                    Expectation(topic="ACID", status="covered", rationale="first label"),
                    Expectation(topic="ACID", status="mentioned", rationale="second label"),
                ])
    with pytest.raises(ValidationError, match="expects a failure"):
        Example(id="empty", category="unusable", difficulty="easy", transcript="",
                description="Cannot both fail and carry labels.", expects_failure="value_error",
                expectations=[Expectation(topic="ACID", status="covered",
                                          rationale="not allowed here")])


def test_topic_selectors_resolve_or_fail_loudly():
    acid, locking, other = topic("ACID Properties"), topic("Locking Protocols"), topic("Locking Trees")
    index = make_index([acid, locking])
    resolved = resolve_dataset(simple_dataset(), index)[0]
    assert resolved.labelled[acid.id].status == "covered"
    assert resolved.labelled[locking.id].status == "mentioned"
    assert resolved.expected_status(acid.id) == "covered"
    assert resolved.expected_status(uuid4()) == "not_covered"

    with pytest.raises(DatasetError, match="No topic in this syllabus version"):
        resolve_dataset(simple_dataset(), make_index([acid]))
    with pytest.raises(DatasetError, match="matches 2 topics"):
        resolve_dataset(simple_dataset(), make_index([acid, locking, other]))
    # An exact title wins over a longer partial match.
    exact = topic("Locking")
    assert make_index([exact, locking]).resolve("Locking", None) is exact
    with pytest.raises(DatasetError, match="no topics to evaluate"):
        SyllabusIndex(Mock(**{"scalars.return_value": []}), uuid4(), uuid4())


def test_implied_negatives_cover_the_rest_of_the_syllabus():
    acid, locking, unrelated = topic("ACID"), topic("Locking"), topic("Hashing Techniques")
    resolved = resolve_dataset(simple_dataset(), make_index([acid, locking, unrelated]))[0]
    assert resolved.implied_negatives == [unrelated.id]
    statistics = dataset_statistics(simple_dataset(), [resolved])
    assert statistics["labelled_expectations"] == 2
    assert statistics["implied_negatives"] == 1
    assert statistics["by_expected_status"] == {"covered": 1, "mentioned": 1}


# --- running the production pipeline -----------------------------------------------

def pipeline(monkeypatch, verdicts, topics=None, provider=None, transcript=TRANSCRIPT):
    topics = topics or [topic("ACID"), topic("Locking")]
    db = Mock()
    db.scalars.return_value = topics
    savepoint = Mock()
    db.begin_nested.return_value = savepoint
    client = Mock()
    client.generate_content.return_value = {"verifications": verdicts}
    monkeypatch.setattr(alignment, "llm_client", client)
    monkeypatch.setattr(runner, "llm_client", client)
    monkeypatch.setattr(alignment, "embed_query", lambda _: [0.1] * 384)
    monkeypatch.setattr(alignment, "embed_documents", lambda texts: [[0.2] * 384 for _ in texts])
    example = resolve_dataset(simple_dataset(), make_index(topics))[0]
    example = example.model_copy(update={"transcript": transcript})
    result = run_example(db, example, uuid4(), uuid4(), provider)
    return result, topics, db, savepoint, client


def test_evaluation_runs_the_real_engine_and_persists_nothing(monkeypatch):
    acid, locking = topic("ACID"), topic("Locking")
    result, topics, db, savepoint, client = pipeline(monkeypatch, [
        {"topic_id": str(acid.id), "status": "covered", "confidence": 0.9,
         "excerpts": ["Atomicity means all or nothing"]},
        {"topic_id": str(locking.id), "status": "mentioned", "confidence": 0.5,
         "excerpts": ["We will cover locking another day"]},
    ], topics=[acid, locking])
    assert result.status == "ok"
    assert result.predicted_status(acid.id) == "covered"
    assert result.predicted_status(locking.id) == "mentioned"
    # Evidence came back through the production validator, with real offsets.
    assert result.predictions[acid.id]["evidence"][0]["text"] == "Atomicity means all or nothing"
    # Isolation: the savepoint is always rolled back and nothing is committed.
    savepoint.rollback.assert_called_once()
    db.commit.assert_not_called()
    assert isinstance(EvaluationEngine(db), alignment.SyllabusAlignmentEngine)
    # Retrieval was observed, not replaced.
    assert set(result.retrieved) == {acid.id, locking.id}
    assert result.chunks == 1 and result.chunks_with_candidates == 1


def test_production_prompt_is_used_unchanged(monkeypatch):
    acid, locking = topic("ACID"), topic("Locking")
    candidates = [acid, locking]
    _, _, _, _, client = pipeline(monkeypatch, [
        {"topic_id": str(acid.id), "status": "not_covered", "confidence": 1.0, "excerpts": []},
    ], topics=candidates, provider="groq")
    sent = client.generate_content.call_args.kwargs
    assert sent["provider"] == "groq"
    # Byte for byte the prompt production sends, so a provider comparison is fair.
    assert sent["prompt"] == alignment.SyllabusAlignmentEngine.verification_prompt(
        TRANSCRIPT, candidates)
    assert "Never invent evidence" in sent["prompt"]
    assert str(acid.id) in sent["prompt"]
    assert sent["request_timeout"] == alignment.VERIFY_TIMEOUT


def test_default_provider_keeps_the_production_fallback_chain(monkeypatch):
    acid = topic("ACID")
    _, _, _, _, client = pipeline(monkeypatch, [
        {"topic_id": str(acid.id), "status": "not_covered", "confidence": 1.0, "excerpts": []},
    ], topics=[acid, topic("Locking")], provider=None)
    # No provider pin, so the client chooses, exactly as a real lecture would.
    assert "provider" not in client.generate_content.call_args.kwargs


def test_refusal_and_infrastructure_failure_are_different_outcomes(monkeypatch):
    acid = topic("ACID")
    verdicts = [{"topic_id": str(acid.id), "status": "not_covered", "confidence": 1.0,
                 "excerpts": []}]
    refused, *_ = pipeline(monkeypatch, verdicts, topics=[acid, topic("Locking")],
                           transcript="   \n ")
    assert refused.status == "refused" and "ValueError" in refused.error
    assert refused.predictions == {}

    # Every provider exhausted: the client raises and the example is a failure, not a verdict.
    broken, _, db, savepoint, client = pipeline(monkeypatch, verdicts,
                                                topics=[acid, topic("Locking")])
    client.generate_content.side_effect = RuntimeError("All providers failed")
    result = run_example(db, broken.example, uuid4(), uuid4(), None)
    assert result.status == "error"
    assert "RuntimeError: All providers failed" in result.error
    # An infrastructure failure must never be reported as a confident negative.
    assert result.predictions == {}

    # Malformed JSON from the verifier on every chunk is also a failure, not a negative.
    client.generate_content.side_effect = None
    client.generate_content.return_value = {"verifications": [{"topic_id": "not-a-uuid"}]}
    malformed = run_example(db, broken.example, uuid4(), uuid4(), None)
    assert malformed.status == "error"
    assert "UnusableVerification" in malformed.error
    assert malformed.predictions == {}

    # A verifier that answers about a topic it was never given is rejected too.
    client.generate_content.return_value = {"verifications": [
        {"topic_id": str(uuid4()), "status": "covered", "confidence": 1.0,
         "excerpts": ["Atomicity means all or nothing"]}]}
    unknown = run_example(db, broken.example, uuid4(), uuid4(), None)
    assert unknown.status == "error" and unknown.predictions == {}


def test_provider_failures_and_fallback_are_recorded(monkeypatch):
    acid = topic("ACID")
    result, _, _, _, _ = pipeline(monkeypatch, [
        {"topic_id": str(acid.id), "status": "covered", "confidence": 0.9,
         "excerpts": ["Atomicity means all or nothing"]},
    ], topics=[acid, topic("Locking")])
    result.calls = [
        {"provider": "gemini", "model": "g", "attempt": 1, "ok": False, "latency_ms": 30000.0,
         "error": "ServerError: 504 DEADLINE_EXCEEDED"},
        {"provider": "groq", "model": "q", "attempt": 1, "ok": True, "latency_ms": 900.0,
         "error": None},
    ]
    assert result.providers_used == ["groq"]
    assert result.fell_back is True
    stats = reliability_metrics(result.calls, [
        {"example": "acid", "status": "ok", "provider_used": "groq", "fell_back": True},
        {"example": "other", "status": "error", "provider_used": None, "fell_back": False},
    ])
    assert stats["timeouts"] == 1
    assert stats["failures_by_provider"] == {"gemini": 1}
    assert stats["served_by_provider"] == {"groq": 1}
    assert stats["infrastructure_failures"] == 1
    assert stats["fallback_rate"] == 0.5
    assert stats["latency_ms"]["mean"] == 900.0
    assert stats["token_usage"] is None


def test_llm_client_pins_a_provider_and_records_attempts(monkeypatch):
    from app.ai.llm import llm_client as module

    client = module.LLMClient.__new__(module.LLMClient)
    client.primary_provider, client.fallback_providers = "gemini", ["groq"]
    client.groq_client, client.gemini_client, client.ollama_client = object(), object(), object()
    client.models = {"gemini": "g", "groq": "q", "ollama": "o"}
    monkeypatch.setattr(module.LLMClient, "_call_gemini",
                        lambda *a, **k: (_ for _ in ()).throw(TimeoutError("504")))
    monkeypatch.setattr(module.LLMClient, "_call_groq", lambda *a, **k: {"ok": True})
    monkeypatch.setattr(module.time, "sleep", lambda _: None)

    with module.record_calls() as calls:
        assert client.generate_content("hello", max_retries=1) == {"ok": True}
    assert [(call["provider"], call["ok"]) for call in calls] == [("gemini", False), ("groq", True)]

    with module.record_calls() as pinned:
        with pytest.raises(Exception, match="All providers failed"):
            client.generate_content("hello", max_retries=1, provider="gemini")
    # Pinned to a failing provider, the failure surfaces instead of being masked.
    assert [call["provider"] for call in pinned] == ["gemini"]


# --- metrics ------------------------------------------------------------------------

def test_classification_metrics_multiclass_and_binary():
    pairs = [("covered", "covered"), ("covered", "mentioned"),
             ("not_covered", "not_covered"), ("not_covered", "covered"),
             ("mentioned", "mentioned"), ("partially_covered", "partially_covered")]
    result = classification_metrics(pairs)
    assert result["total"] == 6
    assert result["accuracy"] == pytest.approx(4 / 6)
    assert result["confusion_matrix"]["covered"]["mentioned"] == 1
    assert result["confusion_matrix"]["not_covered"]["covered"] == 1
    assert result["per_label"]["covered"]["support"] == 2
    binary = result["binary"]
    # covered/partially_covered are positive; mentioned and not_covered are not.
    assert (binary["true_positive"], binary["false_positive"]) == (2, 1)
    assert (binary["false_negative"], binary["true_negative"]) == (1, 2)
    assert binary["false_positive_rate"] == pytest.approx(1 / 3)
    assert binary["negative_labels"] == ["mentioned", "not_covered"]
    assert classification_metrics([])["total"] == 0


def test_evidence_metrics_separate_validity_from_classification():
    transcript = "Atomicity means all or nothing. Locking is for later."
    records = [
        {"predicted": "covered", "transcript": transcript,
         "evidence": [{"text": "Atomicity means all or nothing", "start_time": 1.0}],
         "expected_evidence": ["Atomicity means all or nothing"]},
        {"predicted": "covered", "transcript": transcript,
         "evidence": [{"text": "invented quotation", "start_time": None}],
         "expected_evidence": []},
        {"predicted": "partially_covered", "transcript": transcript, "evidence": [],
         "expected_evidence": ["Locking is for later"]},
        {"predicted": "not_covered", "transcript": transcript, "evidence": [],
         "expected_evidence": []},
    ]
    result = evidence_metrics(records)
    assert result["positive_predictions"] == 3
    assert result["with_evidence"] == 2
    assert result["unsupported_positive_rate"] == pytest.approx(1 / 3)
    assert result["fabricated_spans"] == 1
    assert result["validity_rate"] == pytest.approx(0.5)
    assert result["spans_matching_expected"] == 1
    assert result["span_recall"] == pytest.approx(0.5)
    assert result["timestamped_spans"] == 1
    assert span_overlap("Atomicity means all", "atomicity  MEANS all") == 1.0


def test_retrieval_metrics_distinguish_missing_candidates():
    taught, other, missed = uuid4(), uuid4(), uuid4()
    result = retrieval_metrics([
        {"retrieved": [taught, other], "relevant": [taught], "chunks": 2,
         "chunks_with_candidates": 2},
        {"retrieved": [other], "relevant": [missed], "chunks": 1, "chunks_with_candidates": 0},
    ], top_k=10)
    assert result["recall_at_k"] == pytest.approx(0.5)
    assert result["mean_reciprocal_rank"] == pytest.approx(0.5)
    assert result["relevant_topics_missed"] == 1
    assert result["candidate_rate"] == pytest.approx(2 / 3)


def test_agreement_and_regression_comparison():
    first = {("a", "t1"): "covered", ("a", "t2"): "not_covered"}
    second = {("a", "t1"): "mentioned", ("a", "t2"): "not_covered"}
    result = agreement(first, second)
    assert result["compared"] == 2
    assert result["exact_agreement"] == pytest.approx(0.5)
    assert result["binary_agreement"] == pytest.approx(0.5)
    assert result["disagreements"][0]["a"] == "covered"

    before = {"run_id": "a", "dataset_digest": "d", "metrics": {"classification": {"accuracy": 0.8}},
              "predictions": [
                  {"example": "x", "topic_id": "t1", "expected": "covered", "predicted": "covered"},
                  {"example": "x", "topic_id": "t2", "expected": "not_covered",
                   "predicted": "not_covered"}]}
    after = {"run_id": "b", "dataset_digest": "d", "metrics": {"classification": {"accuracy": 0.6}},
             "predictions": [
                 {"example": "x", "topic_id": "t1", "expected": "covered", "predicted": "mentioned"},
                 {"example": "x", "topic_id": "t2", "expected": "not_covered",
                  "predicted": "covered"}]}
    comparison = compare_runs(before, after)
    assert comparison["dataset_match"] is True
    assert [row["topic"] for row in comparison["regressed"]] == ["t1", "t2"]
    assert len(comparison["new_false_positives"]) == 1
    assert len(comparison["new_false_negatives"]) == 1
    assert comparison["accuracy"]["change"] == pytest.approx(-0.2)


# --- run records, reports and the CLI ----------------------------------------------

def built_run(monkeypatch, tmp_path):
    acid, locking = topic("ACID"), topic("Locking")
    result, topics, *_ = pipeline(monkeypatch, [
        {"topic_id": str(acid.id), "status": "covered", "confidence": 0.9,
         "excerpts": ["Atomicity means all or nothing"]},
        {"topic_id": str(locking.id), "status": "covered", "confidence": 0.8,
         "excerpts": ["We will cover locking another day"]},
    ], topics=[acid, locking])
    index = make_index(topics)
    configuration = {"dataset": "unit_test", "dataset_version": "1.0.0",
                     "dataset_digest": "abc", "syllabus_topics": 2, "providers": ["groq"],
                     "top_k": 10}
    monkeypatch.setattr(report, "RUN_DIR", tmp_path / "runs")
    return report.build_run("unit-test-run", configuration, [result], index), acid, locking


def test_run_record_scores_every_topic_and_classifies_failures(monkeypatch, tmp_path):
    run, acid, locking = built_run(monkeypatch, tmp_path)
    assert run["totals"]["examples"] == 1 and run["totals"]["succeeded"] == 1
    assert run["metrics"]["classification"]["total"] == 2
    # Locking was labelled `mentioned` but predicted `covered`: a false positive.
    assert run["metrics"]["classification"]["binary"]["false_positive"] == 1
    failure = next(item for item in run["failures"] if item["expected"] == "mentioned")
    assert failure["failure"] == "verification_failure"
    assert failure["predicted"] == "covered"
    assert run["metrics"]["evidence"]["validity_rate"] == 1.0
    assert run["metrics"]["retrieval"]["recall_at_k"] == 1.0


def test_reports_and_run_history_round_trip(monkeypatch, tmp_path):
    run, *_ = built_run(monkeypatch, tmp_path)
    directory = report.save_run(run)
    assert (directory / "run.json").is_file() and (directory / "report.md").is_file()
    markdown = (directory / "report.md").read_text(encoding="utf-8")
    assert "# Syllabus alignment evaluation — unit-test-run" in markdown
    assert "Confusion matrix" in markdown and "Evidence quality" in markdown
    assert "Failure analysis" in markdown and "verification_failure" in markdown
    assert report.load_run("unit-test-run")["run_id"] == "unit-test-run"
    assert [item["run_id"] for item in report.list_runs()] == ["unit-test-run"]
    with pytest.raises(FileNotFoundError):
        report.load_run("missing-run")

    second = {**json.loads(json.dumps(run, default=str)), "run_id": "second"}
    for row in second["predictions"]:
        row["predicted"] = row["expected"]
    result, markdown = report.render_comparison(run, second)
    assert len(result["improved"]) == 1
    assert "Regression comparison" in markdown and "Improvements (1)" in markdown


def test_provider_comparison_reports_identical_candidates(monkeypatch, tmp_path):
    run, *_ = built_run(monkeypatch, tmp_path)
    other = json.loads(json.dumps(run, default=str))
    other["predictions"][1]["predicted"] = "mentioned"
    comparison = report.provider_comparison({"gemini": run, "groq": other})
    assert comparison["providers"] == ["gemini", "groq"]
    assert comparison["identical_candidates"] is True
    pair = comparison["agreement"]["gemini_vs_groq"]
    assert pair["compared"] == 2 and pair["exact_agreement"] == pytest.approx(0.5)
    markdown = report.render_markdown(run, comparison)
    assert "## Provider comparison" in markdown and "gemini_vs_groq" in markdown


def test_dry_run_estimate_counts_real_chunks():
    long_text = " ".join(f"Sentence {index} about transactions." for index in range(200))
    examples = [
        SimpleNamespace(id="short", transcript=TRANSCRIPT),
        SimpleNamespace(id="long", transcript=long_text),
        SimpleNamespace(id="blank", transcript="   "),
    ]
    estimate = estimate_cost(examples, ["gemini", "groq"])
    counts = {item["example"]: item["chunks"] for item in estimate["per_example"]}
    assert counts["short"] == 1 and counts["blank"] == 0 and counts["long"] > 1
    assert estimate["verifier_calls"] == estimate["total_chunks"] * 2
    assert estimate["chunk_overlap"] == alignment.settings.SYLLABUS_CHUNK_OVERLAP
    # Pinned providers do not fall back, so the worst case is one attempt each.
    assert estimate["worst_case_attempts"] == estimate["total_chunks"] * 2


def test_cli_argument_validation():
    parser = cli.build_parser()
    with pytest.raises(SystemExit):
        cli.main(["evaluate", "--provider", "groq", "--compare-providers"])
    with pytest.raises(SystemExit):
        cli.main(["compare"])
    with pytest.raises(SystemExit):
        cli.main(["report"])
    with pytest.raises(SystemExit):
        cli.main(["evaluate", "--limit", "0"])
    with pytest.raises(SystemExit):
        cli.main(["nonsense"])
    args = parser.parse_args(["evaluate", "--dataset", "dbms_v1", "--compare-providers"])
    assert cli.providers_for(args) == ["gemini", "groq"]
    args = parser.parse_args(["evaluate", "--provider", "groq"])
    assert cli.providers_for(args) == ["groq"]
    args = parser.parse_args(["evaluate"])
    assert cli.providers_for(args) == [runner.DEFAULT_PROVIDER]


def test_cli_confirmation_blocks_unattended_spending(monkeypatch, capsys):
    estimate = {"verifier_calls": 25, "worst_case_attempts": 75, "examples": 26,
                "providers": ["default"]}
    monkeypatch.setattr("builtins.input", lambda _: "n")
    assert cli.confirm(estimate, assume_yes=False) is False
    monkeypatch.setattr("builtins.input", lambda _: "y")
    assert cli.confirm(estimate, assume_yes=False) is True
    assert cli.confirm(estimate, assume_yes=True) is True

    def no_terminal(_):
        raise EOFError

    monkeypatch.setattr("builtins.input", no_terminal)
    assert cli.confirm(estimate, assume_yes=False) is False
    assert "pass --yes" in capsys.readouterr().err


# --- opt-in integration against real PostgreSQL and pgvector ------------------------

@pytest.mark.skipif(
    __import__("os").getenv("AUDAXITY_DATABASE_INTEGRATION") != "1",
    reason="Requires a migrated database holding a confirmed syllabus version",
)
def test_evaluation_uses_real_pgvector_retrieval_and_writes_nothing(monkeypatch):
    """The real retrieval path, with the verifier mocked so no provider is called."""
    from sqlalchemy import func, select

    from app.ai.syllabus.evaluation.report import build_run
    from app.database.session import SessionLocal
    from app.models.syllabus import SyllabusTopic
    from app.models.syllabus_document import SyllabusDocument
    from app.models.syllabus_mapping import SyllabusMapping

    # tests/test_rag_pipeline.py installs a stub `sentence_transformers` so it never loads
    # the real model. If that stub won the import race, real retrieval cannot run here.
    import sentence_transformers

    if sentence_transformers.SentenceTransformer is object:
        pytest.skip("sentence_transformers is stubbed by another test module in this run")

    with SessionLocal() as db:
        document = db.scalar(select(SyllabusDocument).where(
            SyllabusDocument.is_active.is_(True)))
        if document is None:
            pytest.skip("No confirmed syllabus version in this database")
        index = SyllabusIndex(db, document.course_id, document.id)
        before = (
            db.scalar(select(func.count()).select_from(SyllabusTopic)),
            db.scalar(select(func.count()).select_from(SyllabusMapping)),
        )
        data = load_dataset("dbms_v1")
        chosen = data.filtered(ids={"acid_full", "negative_admin"})
        resolved = resolve_dataset(data, index, chosen)
        assert resolved and all(example.implied_negatives for example in resolved)

        # Credit every retrieved candidate, so retrieval itself decides the outcome.
        def verify(self, chunk, candidates):
            return [Verification(topic_id=item.id, status="covered", confidence=0.9,
                                 excerpts=[chunk[:60]]) for item in candidates]

        monkeypatch.setattr(EvaluationEngine, "verify", verify)
        results = [run_example(db, example, document.course_id, document.id, "groq")
                   for example in resolved]
        assert [result.status for result in results] == ["ok", "ok"]
        for result in results:
            # Real pgvector retrieval returned real candidates, capped by top_k.
            assert 0 < len(result.retrieved) <= alignment.settings.SYLLABUS_TOP_K
            assert set(result.retrieved) <= set(index.by_id)
            assert result.chunks_with_candidates == result.chunks

        run = build_run("integration", {"dataset": "dbms_v1", "top_k": 10,
                                        "syllabus_topics": len(index.topics)}, results, index)
        # Every topic of the version is scored for every example, not only labelled ones.
        assert run["metrics"]["classification"]["total"] == len(index.topics) * len(results)
        assert run["metrics"]["retrieval"]["chunks"] >= len(results)
        assert run["metrics"]["evidence"]["validity_rate"] == 1.0

        after = (
            db.scalar(select(func.count()).select_from(SyllabusTopic)),
            db.scalar(select(func.count()).select_from(SyllabusMapping)),
        )
        assert before == after
