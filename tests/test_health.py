"""The health check must reflect whether the database actually answers."""
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app.api.v1.health import router as health_module
from app.database import database


def client() -> TestClient:
    app = FastAPI()
    app.include_router(health_module.router)
    return TestClient(app)


def test_healthy_when_the_database_answers(monkeypatch):
    monkeypatch.setattr(database, "engine", create_engine("sqlite://"))
    response = client().get("/health/")
    assert response.status_code == 200
    assert response.json()["status"] == "healthy"
    assert response.json()["database"] == "ok"


def test_unhealthy_with_503_when_the_database_is_unreachable(monkeypatch):
    # A file inside a directory that does not exist: SQLite cannot open it.
    unreachable = create_engine("sqlite:///Z:/no/such/dir/audaxity-health.db")
    monkeypatch.setattr(database, "engine", unreachable)
    response = client().get("/health/")
    assert response.status_code == 503
    assert response.json() == {
        "status": "unhealthy",
        "service": "academic-ai-backend",
        "database": "unreachable",
    }
