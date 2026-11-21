"""Run the production alignment pipeline against a ground-truth dataset.

The engine under evaluation is the production `SyllabusAlignmentEngine`. This module
subclasses it only to observe retrieval and to pin a provider; chunking, overlap,
embedding, candidate search, the verifier prompt, evidence validation and multi-chunk
aggregation all run exactly as they do for a real lecture.

Nothing is persisted. Each example runs inside a savepoint that is rolled back, and no
lecture, mapping or syllabus row is created, so an evaluation cannot alter production
data or a student's history.
"""
import logging
import time
from dataclasses import dataclass, field
from uuid import UUID

from pydantic import ValidationError

from app.ai.llm.llm_client import call_context, record_calls
from app.ai.syllabus.alignment import (
    VERIFY_RETRIES, VERIFY_TIMEOUT, SyllabusAlignmentEngine, UnusableVerification,
    VerificationResponse, llm_client, topic_scope, transcript_chunks,
)
from app.ai.syllabus.evaluation.dataset import ResolvedExample, SyllabusIndex
from app.core.config import settings
from app.rag.embeddings import MODEL_NAME

logger = logging.getLogger(__name__)

# "default" means the configured primary provider with its fallback chain, which is what
# production uses. A named provider is pinned with no fallback, so its own failures show.
DEFAULT_PROVIDER = "default"


class EvaluationEngine(SyllabusAlignmentEngine):
    """The production engine with retrieval observed and the provider optionally pinned.

    `timeout` and `max_retries` exist for evaluation only. They default to the production
    values, so an unconfigured run measures exactly what a real lecture would experience.
    """

    def __init__(self, db, provider: str | None = None, timeout: float | None = None,
                 max_retries: int | None = None):
        super().__init__(db)
        self.provider = None if provider in (None, DEFAULT_PROVIDER) else provider
        self.timeout = VERIFY_TIMEOUT if timeout is None else timeout
        self.max_retries = VERIFY_RETRIES if max_retries is None else max_retries
        self.retrieved: list[UUID] = []
        self.retrieved_per_chunk: list[list[UUID]] = []
        self.chunks = 0
        self.chunks_with_candidates = 0

    def retrieve(self, scope, vector, top_k):
        candidates = super().retrieve(scope, vector, top_k)
        self.chunks += 1
        if candidates:
            self.chunks_with_candidates += 1
        identifiers = [topic.id for topic in candidates]
        self.retrieved_per_chunk.append(identifiers)
        for topic_id in identifiers:
            if topic_id not in self.retrieved:
                self.retrieved.append(topic_id)
        return candidates

    def verify(self, chunk, candidates):
        if (self.provider is None and self.timeout == VERIFY_TIMEOUT
                and self.max_retries == VERIFY_RETRIES):
            # Exactly the production call, fallback chain included.
            return super().verify(chunk, candidates)
        return VerificationResponse.model_validate(llm_client.generate_content(
            prompt=self.verification_prompt(chunk, candidates),
            max_retries=self.max_retries, request_timeout=self.timeout,
            **({"provider": self.provider} if self.provider else {}),
        )).verifications


@dataclass
class ExampleResult:
    example: ResolvedExample
    provider: str
    # ok = the pipeline produced predictions; refused = the engine rejected the input,
    # which is itself correct behaviour; error = infrastructure or verifier failure.
    status: str
    predictions: dict[UUID, dict] = field(default_factory=dict)
    retrieved: list[UUID] = field(default_factory=list)
    chunks: int = 0
    chunks_with_candidates: int = 0
    unverified_chunks: int = 0
    calls: list[dict] = field(default_factory=list)
    duration_ms: float = 0.0
    timeout_seconds: float | None = None
    max_retries: int | None = None
    error: str | None = None

    @property
    def providers_used(self) -> list[str]:
        return list(dict.fromkeys(call["provider"] for call in self.calls if call["ok"]))

    @property
    def fell_back(self) -> bool:
        """True when the first provider attempted was not the one that answered."""
        attempted = [call["provider"] for call in self.calls]
        served = self.providers_used
        return bool(attempted and served and attempted[0] != served[0])

    def predicted_status(self, topic_id: UUID) -> str:
        row = self.predictions.get(topic_id)
        return row["status"] if row else "not_covered"


def run_example(db, example: ResolvedExample, course_id: UUID, document_id,
                provider: str | None = None, timeout: float | None = None,
                max_retries: int | None = None, run_id: str | None = None) -> ExampleResult:
    """Execute one example through the production pipeline inside a rolled-back savepoint."""
    engine = EvaluationEngine(db, provider, timeout, max_retries)
    scope = topic_scope(course_id, document_id)
    started = time.monotonic()
    savepoint = db.begin_nested()
    try:
        with record_calls() as calls, call_context(run_id=run_id, example_id=example.id):
            try:
                mappings = engine.align(example.transcript, scope, None)
                status, error = "ok", None
            except UnusableVerification as exc:
                # The verifier answered, but never usably. That is a failure, not a verdict.
                status, error, mappings = "error", f"UnusableVerification: {exc}", []
            except ValueError as exc:
                # The engine refused the input, e.g. an empty transcript.
                status, error, mappings = "refused", f"ValueError: {exc}", []
            except Exception as exc:  # provider exhausted, embedding failure, database error
                logger.warning("Evaluation example %s failed: %s", example.id, exc)
                status, error, mappings = "error", f"{type(exc).__name__}: {exc}", []
    finally:
        # Alignment may flush topic embeddings; evaluation must leave no trace.
        savepoint.rollback()
    return ExampleResult(
        example=example, provider=provider or DEFAULT_PROVIDER, status=status,
        timeout_seconds=engine.timeout, max_retries=engine.max_retries,
        predictions={row["syllabus_topic_id"]: row for row in mappings},
        retrieved=engine.retrieved, chunks=engine.chunks,
        chunks_with_candidates=engine.chunks_with_candidates,
        unverified_chunks=engine.unverified_chunks, calls=list(calls),
        duration_ms=round((time.monotonic() - started) * 1000, 1), error=error,
    )


def prediction_rows(result: ExampleResult, index: SyllabusIndex) -> list[dict]:
    """One row per topic of the syllabus version, pairing the label with the prediction.

    Every topic is included, not only the labelled ones, because a false positive on an
    unlabelled topic is exactly the failure teachers would be misled by.
    """
    example = result.example
    rows = []
    for topic in index.topics:
        expected = example.expected_status(topic.id)
        label = example.labelled.get(topic.id)
        predicted = result.predictions.get(topic.id)
        rows.append({
            "example": example.id,
            "category": example.category,
            "difficulty": example.difficulty,
            "topic_id": topic.id,
            "topic_title": topic.title,
            "unit_title": topic.unit.title if topic.unit else None,
            "expected": expected,
            "predicted": predicted["status"] if predicted else "not_covered",
            "confidence": predicted["confidence"] if predicted else 0.0,
            "evidence": [
                {"text": span["text"], "start_time": span.get("start_time")}
                for span in (predicted["evidence"] if predicted else [])
            ],
            "needs_review": bool(predicted and predicted["needs_review"]),
            "explanation": predicted["explanation"] if predicted else None,
            "expected_evidence": list(label.evidence) if label else [],
            "rationale": label.rationale if label else None,
            "human_review": bool(label and label.human_review),
            "labelled": label is not None,
            "retrieved": topic.id in result.retrieved,
        })
    return rows


def estimate_cost(examples: list[ResolvedExample], providers: list[str]) -> dict:
    """Count the verifier calls a run would make, before anything is sent.

    Chunk counts come from the production chunker, so the estimate tracks the real
    chunk size and overlap. One call per non-empty chunk is the floor; a chunk whose
    retrieval returns nothing is skipped without a call, and the fallback chain can add
    one attempt per configured provider when a provider fails.
    """
    chain = llm_client.configured_providers()
    per_example = []
    for example in examples:
        chunks = [
            chunk for _, chunk in transcript_chunks(
                example.transcript, settings.SYLLABUS_CHUNK_SIZE,
                settings.SYLLABUS_CHUNK_OVERLAP,
            ) if chunk.strip()
        ] if example.transcript.strip() else []
        per_example.append({
            "example": example.id, "characters": len(example.transcript),
            "chunks": len(chunks), "calls_per_provider": len(chunks),
        })
    chunks = sum(item["chunks"] for item in per_example)
    runs = len(providers)
    pinned = [provider for provider in providers if provider != DEFAULT_PROVIDER]
    worst_case = chunks * len(pinned) + chunks * len(chain) * (len(providers) - len(pinned))
    return {
        "examples": len(examples),
        "providers": providers,
        "provider_chain": chain,
        "chunk_size": settings.SYLLABUS_CHUNK_SIZE,
        "chunk_overlap": settings.SYLLABUS_CHUNK_OVERLAP,
        "top_k": settings.SYLLABUS_TOP_K,
        "total_chunks": chunks,
        "verifier_calls": chunks * runs,
        "worst_case_attempts": worst_case,
        "embedding_calls": chunks + runs,
        "note": "Calls are local estimates: a chunk whose retrieval returns no candidate "
                "makes no verifier call, and worst case assumes every attempt fails over.",
        "per_example": per_example,
    }


def run_configuration(dataset_statistics: dict, course_id: UUID, document_id,
                      providers: list[str], index: SyllabusIndex) -> dict:
    """Everything needed to reproduce or fairly compare a run."""
    import hashlib

    sample = index.topics[: settings.SYLLABUS_TOP_K]
    prompt_digest = hashlib.sha256(
        SyllabusAlignmentEngine.verification_prompt("<chunk>", sample).encode("utf-8")
    ).hexdigest()[:16]
    return {
        **dataset_statistics,
        "course_id": str(course_id),
        "syllabus_document_id": str(document_id) if document_id else None,
        "syllabus_topics": len(index.topics),
        "providers": providers,
        "provider_chain": llm_client.configured_providers(),
        "provider_models": {name: llm_client.model_for(name)
                            for name in llm_client.configured_providers()},
        "embedding_model": MODEL_NAME,
        "top_k": settings.SYLLABUS_TOP_K,
        "chunk_size": settings.SYLLABUS_CHUNK_SIZE,
        "chunk_overlap": settings.SYLLABUS_CHUNK_OVERLAP,
        "verification_timeout_seconds": VERIFY_TIMEOUT,
        "verification_retries": VERIFY_RETRIES,
        # The prompt is hashed with a fixed chunk and candidate sample, so a prompt edit
        # changes the digest and a run comparison can attribute the difference to it.
        "verifier_prompt_digest": prompt_digest,
    }
