"""Every response carries a request id; an unexpected error names it as a reference."""
import logging

from fastapi import APIRouter
from fastapi.testclient import TestClient

from app.core.logging import RequestIdFilter, incoming_request_id, request_id
from app.main import app

boom = APIRouter()


@boom.get("/__test_boom")
def explode():
    raise RuntimeError("database fell over")


app.include_router(boom)


def test_every_response_has_a_request_id():
    response = TestClient(app).get("/")
    assert len(response.headers["x-request-id"]) == 16


def test_a_sane_proxy_id_is_kept_and_anything_else_replaced():
    assert incoming_request_id("abc12345-proxy") == "abc12345-proxy"
    assert incoming_request_id("<script>") != "<script>"
    assert incoming_request_id(None)


def test_an_unexpected_error_is_json_with_a_reference(caplog):
    client = TestClient(app, raise_server_exceptions=False)
    with caplog.at_level(logging.ERROR):
        response = client.get("/__test_boom", headers={"X-Request-ID": "trace-00000001"})
    assert response.status_code == 500
    assert "reference trace-00000001" in response.json()["detail"]
    assert "database fell over" not in response.text
    assert any("Unhandled error" in record.message for record in caplog.records)


def test_log_lines_carry_the_request_id():
    record = logging.LogRecord("x", logging.INFO, __file__, 1, "hello", None, None)
    token = request_id.set("req-12345678")
    try:
        RequestIdFilter().filter(record)
    finally:
        request_id.reset(token)
    assert record.request_id == "req-12345678"


def test_the_error_answer_reaches_the_website_through_cors():
    client = TestClient(app, raise_server_exceptions=False)
    response = client.get("/__test_boom", headers={"Origin": "http://localhost:5173"})
    assert response.status_code == 500
    assert response.headers.get("access-control-allow-origin") == "http://localhost:5173"
