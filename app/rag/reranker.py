from __future__ import annotations
from functools import lru_cache
from typing import TYPE_CHECKING
import os

if TYPE_CHECKING:
    from sentence_transformers import CrossEncoder


MODEL_NAME = "BAAI/bge-reranker-base"
ENABLE_RERANKER = os.getenv("ENABLE_RERANKER", "true").lower() == "true"


def _installed() -> bool:
    from importlib.util import find_spec

    try:
        return find_spec("sentence_transformers") is not None
    except (ImportError, ValueError):
        return False


def reranker_enabled() -> bool:
    """On, and possible here.

    The cross-encoder lives in the "ai" dependency group. An API host without it
    (the free Render deployment) used to reach `get_reranker()` on every search
    and study-companion answer and fail with ImportError; there the hybrid search
    order is kept instead, which is what the setting off already did.
    """
    return ENABLE_RERANKER and _installed()


@lru_cache(maxsize=1)
def get_reranker() -> CrossEncoder:
    from sentence_transformers import CrossEncoder
    return CrossEncoder(
        MODEL_NAME,
        max_length=512,
        device="cpu",
    )


def rerank(
    query: str,
    chunks,
    top_k: int = 3,
):
    """
    Rerank chunks using cross-encoder.
    Disabled by default for performance; enable via ENABLE_RERANKER=true env var.
    """
    if not chunks:
        return []

    if not reranker_enabled():
        # Skip reranking, return chunks with dummy scores
        return [
            {
                "chunk": chunk,
                "score": 0.5,
            }
            for chunk in chunks[:top_k]
        ]

    model = get_reranker()

    pairs = [
        [query, chunk.content]
        for chunk in chunks
    ]

    scores = model.predict(
        pairs,
        show_progress_bar=False,
        batch_size=8,
    )

    ranked = sorted(
        zip(chunks, scores),
        key=lambda x: float(x[1]),
        reverse=True,
    )

    return [
        {
            "chunk": chunk,
            "score": float(score),
        }
        for chunk, score in ranked[:top_k]
    ]


_warming = False
_warm_lock = __import__("threading").Lock()


def _warm_in_background() -> None:
    global _warming
    with _warm_lock:
        if _warming:
            return
        _warming = True

    def load():
        global _warming
        try:
            get_reranker()
        except Exception:  # pragma: no cover - logged by the caller's absence of scores
            pass
        finally:
            _warming = False

    __import__("threading").Thread(target=load, name="reranker-warm", daemon=True).start()


def rerank_if_ready(query: str, chunks, top_k: int = 3):
    """Rerank only if the cross-encoder is already loaded; never block on loading it.

    Loading the model the first time can mean a large download, and a student who
    is waiting for an answer should not wait for that. Until the model is ready,
    the hybrid search order is kept and the model loads in the background.
    """
    if not chunks:
        return []
    if reranker_enabled() and get_reranker.cache_info().currsize:
        return rerank(query, chunks, top_k=top_k)
    if reranker_enabled():
        _warm_in_background()
    return [{"chunk": chunk, "score": 1.0 / (index + 1)}
            for index, chunk in enumerate(chunks[:top_k])]
