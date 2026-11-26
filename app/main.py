import logging
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.v1.router import api_router
from app.middleware.cors import setup_cors

logger = logging.getLogger(__name__)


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

    if os.getenv("AUDAXITY_SKIP_MODEL_WARMUP") == "1":
        logger.info("Skipping embedding model warm-up (AUDAXITY_SKIP_MODEL_WARMUP=1)")
    else:
        from app.rag.embeddings import warm_embedding_model

        threading.Thread(
            target=warm_embedding_model, name="embedding-warmup", daemon=True
        ).start()
    yield


app = FastAPI(
    title="Academic AI API",
    description="Backend API for the Academic AI platform",
    version="1.0.0",
    lifespan=lifespan,
)

app.include_router(api_router)

setup_cors(app)


@app.get("/")
async def root():
    return {
        "message": "Academic AI Backend is running"
    }
