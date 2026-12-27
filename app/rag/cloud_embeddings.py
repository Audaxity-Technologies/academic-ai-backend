"""BGE embeddings from Cloudflare Workers AI, for hosts that cannot load the model.

Cloudflare serves the model this codebase stores vectors from,
BAAI/bge-small-en-v1.5, so switching provider does not invalidate a single stored
vector — on two conditions, both met here:

- **CLS pooling.** The model's own sentence-transformers configuration pools the
  first token, and that is what the local path computes. Cloudflare defaults to
  mean pooling for compatibility with its older output, which would give vectors
  in a different space. `pooling: "cls"` is asked for on every call.
- **Unit length.** The local path normalises (`normalize_embeddings=True`) and
  pgvector compares by cosine distance; the vectors are normalised here too, so
  any difference in Cloudflare's own scaling cannot matter.

The query instruction prefix is added by the caller, `embeddings.embed_query`, so
both providers see exactly the same text.
"""
from __future__ import annotations

import logging
import math
import threading

from app.core.config import settings
from app.rag.embeddings import EmbeddingsUnavailable

logger = logging.getLogger(__name__)

MODEL = "@cf/baai/bge-small-en-v1.5"
DIMENSIONS = 384
BATCH = 50  # comfortably under the per-request limit of the endpoint

_client = None
_client_lock = threading.Lock()


UNANSWERED = "The hosted embedding service is not answering right now."


class CloudEmbeddingsFailed(EmbeddingsUnavailable):
    """Cloudflare did not return embeddings: down, out of allowance, or refused.

    An `EmbeddingsUnavailable`, so every caller already treats it correctly: the
    tutor and search fall back to keywords, and confirming a syllabus says to try
    again rather than failing with a stack trace.
    """


def available() -> bool:
    return bool(settings.CLOUDFLARE_ACCOUNT_ID and settings.CLOUDFLARE_AI_TOKEN)


def _http():
    global _client
    with _client_lock:
        if _client is None:
            import httpx

            _client = httpx.Client(timeout=httpx.Timeout(30.0, connect=10.0))
        return _client


def _normalise(vector: list[float]) -> list[float]:
    length = math.sqrt(sum(value * value for value in vector))
    return [value / length for value in vector] if length else vector


def embed(texts: list[str]) -> list[list[float]]:
    if not texts:
        return []
    url = (f"https://api.cloudflare.com/client/v4/accounts/"
           f"{settings.CLOUDFLARE_ACCOUNT_ID}/ai/run/{MODEL}")
    headers = {"Authorization": f"Bearer {settings.CLOUDFLARE_AI_TOKEN}"}
    vectors: list[list[float]] = []
    for start in range(0, len(texts), BATCH):
        batch = texts[start:start + BATCH]
        import httpx

        try:
            response = _http().post(url, headers=headers,
                                    json={"text": batch, "pooling": "cls"})
        except httpx.HTTPError as exc:
            logger.warning("Cloudflare Workers AI unreachable: %s", type(exc).__name__)
            raise CloudEmbeddingsFailed(UNANSWERED) from exc
        if response.status_code != 200:
            # The body can echo the request; the status is enough to diagnose, and
            # keeps lecture text out of the log.
            logger.warning("Cloudflare Workers AI returned HTTP %s", response.status_code)
            raise CloudEmbeddingsFailed(UNANSWERED)
        try:
            payload = response.json()
        except ValueError as exc:
            raise CloudEmbeddingsFailed(UNANSWERED) from exc
        data = (payload.get("result") or {}).get("data")
        if not payload.get("success", True) or not isinstance(data, list) \
                or len(data) != len(batch) \
                or any(len(row) != DIMENSIONS for row in data):
            logger.warning("Cloudflare Workers AI returned no usable embeddings")
            raise CloudEmbeddingsFailed(UNANSWERED)
        vectors.extend(_normalise([float(value) for value in row]) for row in data)
    return vectors
