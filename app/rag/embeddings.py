from __future__ import annotations

import logging
import threading
from functools import lru_cache
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sentence_transformers import SentenceTransformer

logger = logging.getLogger(__name__)

MODEL_NAME = "BAAI/bge-small-en-v1.5"

# Why this is a named error rather than an ImportError reaching the route:
#
# sentence-transformers (and the PyTorch it brings) is in the "ai" dependency group,
# installed on the machine that does the heavy work. An API process does not install
# it, because the two together are larger than the memory a small host has. That is a
# deployment choice, so a request that needs an embedding on such a host is not a bug
# to report as a 500 — it is a thing this deployment cannot do right now, and the
# person asking deserves to be told which.
#
# The model is never substituted. Stored vectors are 384-dimensional BGE, and an
# embedding from any other model would be quietly meaningless against them, so the
# only honest answers are "the real model, or none".


class EmbeddingsUnavailable(RuntimeError):
    """This process cannot make embeddings: the model is not installed here."""


UNAVAILABLE_MESSAGE = (
    "Semantic search and syllabus matching run on the AI worker, which is not "
    "available here. Everything else keeps working."
)

# Constructing the model is the expensive part, and it is not thread-safe to do twice:
# `lru_cache` does not hold a lock across a miss, so two requests arriving together
# would each build their own copy and each pay the full cost. Loading measured 16.7
# seconds warm on a CPU-only host, and far longer cold, because SentenceTransformer
# contacts the Hugging Face hub to check the revision on every construction.
_LOAD_LOCK = threading.Lock()


@lru_cache(maxsize=1)
def _load_model() -> SentenceTransformer:
    try:
        from sentence_transformers import SentenceTransformer
    except ImportError as error:
        raise EmbeddingsUnavailable(UNAVAILABLE_MESSAGE) from error

    return SentenceTransformer(MODEL_NAME)


def local_available() -> bool:
    """Whether the local model could be loaded here: an import check only."""
    from importlib.util import find_spec

    try:
        return find_spec("sentence_transformers") is not None
    except (ImportError, ValueError):
        return False


def provider() -> str:
    """Who makes embeddings on this host: "local", "cloudflare" or "none".

    EMBEDDING_PROVIDER picks one outright. "auto" keeps the local model wherever it
    is installed, and uses Cloudflare (same model, same vectors) on a host without it
    when its credentials are set.
    """
    from app.core.config import settings
    from app.rag import cloud_embeddings

    chosen = settings.EMBEDDING_PROVIDER
    if chosen == "local":
        return "local" if local_available() else "none"
    if chosen == "cloudflare":
        return "cloudflare" if cloud_embeddings.available() else "none"
    if local_available():
        return "local"
    return "cloudflare" if cloud_embeddings.available() else "none"


def embeddings_available() -> bool:
    """Whether this process could make an embedding, without loading anything.

    It answers in microseconds and says nothing about whether the local weights are
    downloaded, which is what `warm_embedding_model` is for.
    """
    return provider() != "none"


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
    if provider() != "local":
        return provider() == "cloudflare"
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

    chosen = provider()
    if chosen == "none":
        raise EmbeddingsUnavailable(UNAVAILABLE_MESSAGE)
    if chosen == "cloudflare":
        from app.rag import cloud_embeddings

        return cloud_embeddings.embed(list(texts))

    model = get_embedding_model()

    embeddings = model.encode(
        texts,
        normalize_embeddings=True,
        batch_size=32,
        show_progress_bar=False,
    )

    return embeddings.tolist()


QUERY_INSTRUCTION = "Represent this sentence for searching relevant passages: "


def embed_query(query: str) -> list[float]:
    query_text = QUERY_INSTRUCTION + query

    chosen = provider()
    if chosen == "none":
        raise EmbeddingsUnavailable(UNAVAILABLE_MESSAGE)
    if chosen == "cloudflare":
        from app.rag import cloud_embeddings

        return cloud_embeddings.embed([query_text])[0]

    model = get_embedding_model()

    embedding = model.encode(
        query_text,
        normalize_embeddings=True,
    )

    return embedding.tolist()
