"""Application logging, with the request each line belongs to.

Every request gets an id (`X-Request-ID`: taken from the reverse proxy when it
sends a sane one, otherwise generated), which is put on every log line written
while handling it and returned in the response header. An unexpected error
answers with that id as a reference, so "it said reference 3f9c2a1b" leads
straight to the stack trace in the logs.
"""
import json
import logging
import re
import sys
import uuid
from contextvars import ContextVar

LOG_FORMAT = "%(asctime)s | %(levelname)-8s | %(request_id)s | %(name)s | %(message)s"

DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

request_id: ContextVar[str] = ContextVar("request_id", default="-")

_SAFE_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")


class RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id.get()
        return True


def setup_logging(level: str = "INFO") -> None:
    """Configure application-wide logging. Uvicorn's own loggers are left alone."""
    handler = logging.StreamHandler(sys.stdout)
    handler.addFilter(RequestIdFilter())
    handler.setFormatter(logging.Formatter(LOG_FORMAT, DATE_FORMAT))
    logging.basicConfig(level=getattr(logging, level.upper(), logging.INFO),
                        handlers=[handler], force=True)
    # Every outgoing HTTP call (AI providers, the model hub) at INFO is noise, and
    # request URLs do not belong in logs by default.
    for noisy in ("httpx", "httpcore", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def get_logger(name: str) -> logging.Logger:
    """Return a logger for the given module name."""

    return logging.getLogger(name)


def incoming_request_id(value: str | None) -> str:
    """The proxy's id if it is a plain token, else a new one. Never echo arbitrary input."""
    if value and _SAFE_ID.match(value):
        return value
    return uuid.uuid4().hex[:16]


class RequestIdMiddleware:
    """Pure ASGI, so streaming responses and background tasks are untouched."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = dict(scope.get("headers") or [])
        rid = incoming_request_id(headers.get(b"x-request-id", b"").decode("latin-1"))
        token = request_id.set(rid)

        async def send_with_id(message):
            if message["type"] == "http.response.start":
                message.setdefault("headers", [])
                message["headers"] = list(message["headers"]) + [
                    (b"x-request-id", rid.encode("latin-1"))]
            await send(message)

        started = False

        async def tracked(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send_with_id(message)

        try:
            await self.app(scope, receive, tracked)
        except Exception:
            # An error nobody anticipated: log it in full with this request's id,
            # and tell the user a reference instead of a bare "Internal Server
            # Error", which a teacher cannot act on and support cannot find.
            logging.getLogger("app.errors").exception("Unhandled error")
            if started:
                raise
            body = json.dumps({"detail": "Something went wrong on our side. If it keeps "
                               f"happening, contact support with reference {rid}."}).encode()
            await send_with_id({"type": "http.response.start", "status": 500, "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode())]})
            await send_with_id({"type": "http.response.body", "body": body})
        finally:
            request_id.reset(token)
