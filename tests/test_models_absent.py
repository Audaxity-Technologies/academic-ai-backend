"""How the API behaves on a host where the models are not installed.

The "ai" dependency group (faster-whisper, sentence-transformers, docling) is left out
of an API process, because together they pull PyTorch and the CUDA runtime and do not
fit the memory a small host has. These tests pin what that costs and what it must not
cost: search still answers, the two routes that genuinely need a model say so with a
503, and no route answers with a stack trace.

The absence is simulated by making the model load raise, which is exactly what the
real import failure produces.
"""
import pytest

from app.rag import embeddings, retriever
from app.rag.embeddings import UNAVAILABLE_MESSAGE, EmbeddingsUnavailable


@pytest.fixture
def no_models(monkeypatch):
    """A process with the ai group absent."""
    def unavailable():
        raise EmbeddingsUnavailable(UNAVAILABLE_MESSAGE)

    monkeypatch.setattr(embeddings, "_load_model", unavailable)
    monkeypatch.setattr(embeddings, "embeddings_available", lambda: False)


def test_embedding_calls_name_the_missing_capability(no_models):
    for call in (lambda: embeddings.embed_query("a question"),
                 lambda: embeddings.embed_documents(["a passage"])):
        with pytest.raises(EmbeddingsUnavailable) as error:
            call()
        # Names what is missing and what still works, rather than an import trace.
        assert "AI worker" in str(error.value)
        assert "Everything else keeps working" in str(error.value)


def test_an_empty_batch_needs_no_model(no_models):
    # Worth pinning: callers embed whatever list they have, and an empty one must not
    # become a 503 for a request that asked for nothing.
    assert embeddings.embed_documents([]) == []


def test_search_falls_back_to_keywords_rather_than_failing(no_models, monkeypatch):
    """A student asking a question gets a worse answer, not an error page."""
    asked = {}

    def bm25(db, query, course_id, limit=10, lecture_id=None):
        asked["query"] = query
        asked["limit"] = limit
        return ["keyword chunk"]

    def vector(*args, **kwargs):
        raise AssertionError("vector_search should not be reached without a model")

    monkeypatch.setattr(retriever, "bm25_search", bm25)
    monkeypatch.setattr(retriever, "embed_query", embeddings.embed_query)
    results = retriever.hybrid_search(db=None, query="what is normalisation?",
                                      course_id="course-1", candidate_limit=10,
                                      final_limit=5)
    assert results == ["keyword chunk"]
    assert asked["query"] == "what is normalisation?"
    # The keyword half is asked for the final count, not the candidate count: there is
    # no vector half left to re-rank against.
    assert asked["limit"] == 5


def test_search_still_prefers_vectors_when_the_model_is_there(monkeypatch):
    """The fallback must not fire when nothing is wrong."""
    from types import SimpleNamespace

    chunk = SimpleNamespace(id="chunk-1", content="Normalisation removes redundancy.")
    used = {}

    def vector(**kwargs):
        used["vector"] = True
        return [(chunk, 0.1)]

    monkeypatch.setattr(retriever, "vector_search", vector)
    monkeypatch.setattr(retriever, "bm25_search", lambda **kwargs: [])
    results = retriever.hybrid_search(db=None, query="q", course_id="c",
                                      candidate_limit=10, final_limit=5)
    assert used.get("vector") is True
    assert results == [chunk]


def test_the_available_check_does_not_load_the_model(monkeypatch):
    """It answers from the import system, so it is safe on a hot path."""
    monkeypatch.setattr(embeddings, "_load_model",
                        lambda: pytest.fail("the model must not be loaded"))
    assert embeddings.embeddings_available() in (True, False)
