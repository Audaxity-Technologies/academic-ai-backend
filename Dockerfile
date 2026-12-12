# Audaxity API. Build:  docker build -t audaxity-api .
# Configuration comes from the environment at run time (see DEPLOYMENT.md); the
# image holds no secrets. Runtime files (uploads, generated notes and slides) are
# written under /app and must be on persistent volumes, see docker-compose.prod.yml.
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    HF_HOME=/app/.cache/huggingface

COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv

WORKDIR /app

# Dependencies first, so a code change does not reinstall them.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY . .
RUN uv sync --frozen --no-dev \
 && mkdir -p uploads outputs debug_outputs syllabus_output .cache/huggingface \
 && useradd --system --uid 10001 --home /app audaxity \
 && chown -R audaxity /app/uploads /app/outputs /app/debug_outputs /app/syllabus_output /app/.cache

USER audaxity
ENV PATH="/app/.venv/bin:$PATH"
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health/', timeout=4).status == 200 else 1)"

# One worker: lecture processing runs as in-process background tasks and the
# sign-in throttle counts in memory. Scale with more containers only after
# moving both to shared infrastructure (see DEPLOYMENT.md).
# --proxy-headers so sign-in limits and logs see the real client address; set
# FORWARDED_ALLOW_IPS to the reverse proxy's address.
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1 --proxy-headers --forwarded-allow-ips \"${FORWARDED_ALLOW_IPS:-127.0.0.1}\""]
