import logging

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.database import database

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/health",
    tags=["Health"],
)


def database_reachable() -> bool:
    try:
        with database.engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return True
    except Exception:  # noqa: BLE001 - any failure means "not reachable"
        logger.warning("Health check: database unreachable", exc_info=True)
        return False


@router.get("/")
def health_check():
    """Reports healthy only when the database answers a query.

    It used to return "healthy" unconditionally, so a database outage looked fine
    to anything watching it. A plain (non-async) handler so the blocking query
    runs in the thread pool, not on the event loop.
    """
    if database_reachable():
        return {
            "status": "healthy",
            "service": "academic-ai-backend",
            "database": "ok",
        }
    return JSONResponse(
        status_code=503,
        content={
            "status": "unhealthy",
            "service": "academic-ai-backend",
            "database": "unreachable",
        },
    )
