import os
import logging
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.v1.router import api_router
from app.core.logging import RequestIdMiddleware, setup_logging
from app.middleware.cors import setup_cors

logger = logging.getLogger(__name__)


def refuse_unsafe_start() -> None:
    """Stop the server from starting with settings that would make it unsafe.

    The signing secret used to fall back to a placeholder when JWT_SECRET_KEY was not
    set, so a server deployed without it would accept tokens anyone could forge.
    """
    from app.core.config import settings, unsafe_settings

    problems = unsafe_settings(settings)
    if problems:
        for problem in problems:
            logger.critical(problem)
        raise RuntimeError("Unsafe configuration: " + " ".join(problems))


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Warm the embedding model in the background as the server starts.

    Confirming a syllabus embeds its topics, and while encoding is fast (0.1s for 93
    topics) the first model load is not: 16.7 seconds warm on a CPU-only host, and
    minutes cold, because SentenceTransformer checks the Hugging Face hub for the
    model revision each time it is constructed. That cost used to land inside the
    teacher's confirm request, which then outlived the browser's patience and looked
    like a connection failure while the work carried on server-side.

    A daemon thread rather than an awaited call: boot stays instant, so health checks
    and every route that needs no embeddings are available immediately. A confirm that
    arrives before the warm-up finishes simply waits on the same load lock instead of
    starting a second one. Set AUDAXITY_SKIP_MODEL_WARMUP=1 to skip it, which the
    test suite and any import-only tooling want.
    """
    import os

    setup_logging(os.getenv("LOG_LEVEL", "INFO"))
    refuse_unsafe_start()
    if os.getenv("AUDAXITY_SKIP_MODEL_WARMUP") == "1":
        logger.info("Skipping embedding model warm-up (AUDAXITY_SKIP_MODEL_WARMUP=1)")
    else:
        from app.rag.embeddings import warm_embedding_model

        threading.Thread(
            target=warm_embedding_model, name="embedding-warmup", daemon=True
        ).start()
    yield


# The interactive API docs list every route and schema. Useful on a laptop; on a
# public deployment they are a map for whoever is probing it, so they are off
# unless PUBLIC_API_DOCS=1 (2026-12 security audit).
_docs = os.getenv("PUBLIC_API_DOCS", "1" if not os.getenv("RENDER") else "0") == "1"

app = FastAPI(
    title="Academic AI API",
    description="Backend API for the Academic AI platform",
    version="1.0.0",
    lifespan=lifespan,
    docs_url="/docs" if _docs else None,
    redoc_url="/redoc" if _docs else None,
    openapi_url="/openapi.json" if _docs else None,
)

app.include_router(api_router)

# Inside CORS (middleware added later runs first), so the JSON answer to an
# unexpected error still carries CORS headers and the website can show its
# reference instead of reporting a connection failure.
app.add_middleware(RequestIdMiddleware)
setup_cors(app)


@app.get("/")
async def root():
    return {
        "message": "Academic AI Backend is running"
    }
