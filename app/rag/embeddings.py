from __future__ import annotations

import logging
import threading
from functools import lru_cache
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sentence_transformers import SentenceTransformer

logger = logging.getLogger(__name__)

MODEL_NAME = "BAAI/bge-small-en-v1.5"

# Constructing the model is the expensive part, and it is not thread-safe to do twice:
# `lru_cache` does not hold a lock across a miss, so two requests arriving together
# would each build their own copy and each pay the full cost. Loading measured 16.7
# seconds warm on a CPU-only host, and far longer cold, because SentenceTransformer
# contacts the Hugging Face hub to check the revision on every construction.
_LOAD_LOCK = threading.Lock()


@lru_cache(maxsize=1)
def _load_model() -> SentenceTransformer:
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer(MODEL_NAME)


def get_embedding_model() -> SentenceTransformer:
    """The shared embedding model, loaded at most once per process."""
    with _LOAD_LOCK:
        return _load_model()


def warm_embedding_model() -> bool:
    """Load the model ahead of the first request. Never raises.

    Called at startup. Embedding happens inside the syllabus confirmation request,
    and the encode itself is fast — 0.1 seconds for 93 topics — but the first load is
    not. Paying that cost at boot rather than inside a teacher's click is the whole
    point: confirming a syllabus used to appear to hang, and the request outlived the
    browser's patience while the model downloaded.

    Failure is logged and swallowed: a host that cannot reach the Hugging Face hub at
    boot should still start and serve every route that needs no embeddings, and the
    first request that does need them will try again and report a real error.
    """
    try:
        get_embedding_model()
        logger.info("Embedding model %s is loaded and ready", MODEL_NAME)
        return True
    except Exception:
        logger.exception(
            "Could not preload embedding model %s; the first request that needs it "
            "will load it instead", MODEL_NAME,
        )
        return False


def embed_documents(texts: list[str]) -> list[list[float]]:
    if not texts:
        return []

    model = get_embedding_model()

    embeddings = model.encode(
        texts,
        normalize_embeddings=True,
        batch_size=32,
        show_progress_bar=False,
    )

    return embeddings.tolist()


def embed_query(query: str) -> list[float]:
    model = get_embedding_model()

    query_text = (
        "Represent this sentence for searching relevant passages: "
        + query
    )

    embedding = model.encode(
        query_text,
        normalize_embeddings=True,
    )

    return embedding.tolist()
