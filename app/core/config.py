from functools import lru_cache
from typing import Literal
from pathlib import Path

import json
from typing import Annotated

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


BASE_DIR = Path(__file__).resolve().parents[2]


import os

class Settings(BaseSettings):
    # Application
    APP_NAME: str = "Academic AI API"
    APP_VERSION: str = "1.0.0"
    DEBUG: bool = False

    # Database
    DATABASE_URL: str = os.getenv("DATABASE_URL", "sqlite:///./test.db")

    # The browser origins allowed to call the API. Set CORS_ORIGINS in production to
    # the website's own address, comma-separated or as a JSON list. "*" is refused:
    # it would let any website call the API from a signed-in teacher's browser.
    CORS_ORIGINS: Annotated[list[str], NoDecode] = [
        "http://localhost:5173", "http://127.0.0.1:5173"]

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def _split_origins(cls, value):
        if isinstance(value, str):
            text = value.strip()
            if text.startswith("["):
                return json.loads(text)
            return [item.strip().rstrip("/") for item in text.split(",") if item.strip()]
        return value

    # How a PDF syllabus is turned into text.
    #
    # "native" uses PyMuPDF: measured at 0.9 seconds for a two-page syllabus on a
    # CPU-only host, and it is already the parser's own fallback path, so the output
    # shape and its "review table layout" warning are both well-trodden.
    #
    # "docling" runs Docling's PDF pipeline, which gives better table structure and
    # reading order — but it is a vision layout model, and on a CPU-only host it ran
    # for over twelve minutes on that same two-page file without finishing. Parsing
    # happens inside the HTTP request, so the client always gave up first: the
    # document was left stuck at `extracting` and the browser reported a connection
    # failure. That is the defect this setting exists to prevent.
    #
    # Default "native" therefore: a syllabus that parses in a second beats a better
    # layout nobody ever sees. Set "docling" only for offline or batch use, or on a
    # host with a GPU, and never behind the synchronous endpoint on CPU alone.
    #
    # DOCX is unaffected: that path has no alternative to Docling, and Docling's DOCX
    # conversion is an XML read rather than vision inference, so it is fast.
    SYLLABUS_PDF_EXTRACTION: Literal["native", "docling"] = "native"

    # Where the parts of this system that several processes must agree about
    # are kept: the sign-in limit, the per-person AI allowance, the guard against
    # the same lecture being submitted twice, and the queue of lectures waiting
    # to be turned into notes.
    #
    # Empty (the default) means single-process: all four live in this process's
    # memory and lecture notes are made inside the API process, which is correct
    # for a laptop and for one small server, and is what this project did before.
    # It is also the reason the API cannot be run with more than one worker —
    # two processes would each grant a full allowance, and each hold their own
    # idea of what is in flight.
    #
    # Set it (redis://host:6379/0) and all four move to Redis, the API only
    # enqueues lectures, and `scripts/worker.py` does the work. That is the
    # configuration that scales past one process.
    REDIS_URL: str = ""

    # Where a lecture's notes are made. "auto" queues it when REDIS_URL is set and
    # makes it inside the API otherwise. "in_process" makes it inside the API even
    # when Redis is configured: the hosted setup that keeps Redis for shared limits
    # but has no worker reading the queue, because the heavy steps are cloud calls.
    LECTURE_JOBS: str = Field(default="auto", pattern="^(auto|queue|in_process)$")

    # Who turns a lecture recording into text, and who makes embeddings.
    #
    # "local" is the original path: faster-whisper and BGE on this machine, from the
    # "ai" dependency group. "groq" and "cloudflare" are hosted models, so a small
    # host that cannot hold the models can still do the work. "auto" uses the local
    # model when it is installed and the hosted one otherwise.
    #
    # Cloudflare serves the same BAAI/bge-small-en-v1.5 the local path loads, asked
    # for the same CLS pooling and normalised the same way, so vectors from either
    # are comparable and nothing stored has to be embedded again.
    TRANSCRIPTION_PROVIDER: str = Field(default="auto", pattern="^(auto|local|groq)$")
    GROQ_LECTURE_STT_MODEL: str = "whisper-large-v3"
    EMBEDDING_PROVIDER: str = Field(default="auto", pattern="^(auto|local|cloudflare)$")
    CLOUDFLARE_ACCOUNT_ID: str = ""
    CLOUDFLARE_AI_TOKEN: str = ""

    # The connection pool, stated rather than defaulted. SQLAlchemy's default of
    # 5 + 10 overflow is per process, so four API workers and a worker process
    # would reach 75 connections against PostgreSQL's usual max of 100.
    DB_POOL_SIZE: int = Field(default=10, ge=1, le=100)
    DB_MAX_OVERFLOW: int = Field(default=10, ge=0, le=100)

    # How long raw teaching media is kept after a lecture is finished.
    #
    # Once notes exist, the recording and the intermediate transcript have done
    # their job. They are also the most sensitive thing this system stores — the
    # unedited voices of a room that, in a school, is full of children — and
    # keeping them forever is a liability with no corresponding use. Retry needs
    # them, so only lectures that finished are ever purged; a failed lecture
    # keeps its source until someone deals with it.
    #
    # 0 disables purging for that kind of file, for an institution whose own
    # policy says to keep it.
    RETENTION_RECORDING_DAYS: int = Field(default=90, ge=0, le=3650)
    RETENTION_DEBUG_DAYS: int = Field(default=90, ge=0, le=3650)
    # How many proxies stand in front of the API and append to X-Forwarded-For.
    # Per-address sign-in limits read the entry that many places from the right,
    # the one a proxy wrote rather than the client (app/core/client_address.py).
    TRUSTED_PROXY_HOPS: int = Field(default=0, ge=0, le=5)
    # Product analytics (app/services/product_analytics.py). Off records nothing.
    ANALYTICS_ENABLED: bool = True
    ANALYTICS_RETENTION_DAYS: int = Field(default=180, ge=1, le=3650)

    # Where lecture audio, syllabi and generated documents are kept
    # (app/services/storage.py).
    #
    # "local" is the directory tree this project has always used, and is correct for a
    # laptop and for the single-server deployment. It is also the rollback from any
    # cloud deployment: one setting, no data migration, because the local tree is never
    # written to by the hosted one.
    #
    # "upstash_blob" stores objects in a private bucket over HTTPS, which a hosted API
    # needs for two reasons: its own filesystem is temporary, and it no longer shares a
    # disk with the AI worker. Needs UPSTASH_BLOB_TOKEN in the environment.
    STORAGE_BACKEND: Literal["local", "upstash_blob"] = "local"
    # Root for the local backend. Keys become paths beneath it.
    STORAGE_LOCAL_ROOT: str = "storage"

    SYLLABUS_TOP_K: int = Field(default=10, ge=1, le=40)
    SYLLABUS_CHUNK_SIZE: int = Field(default=1800, ge=200, le=6000)
    # Carried between transcript windows so teaching that straddles a boundary is still verified.
    SYLLABUS_CHUNK_OVERLAP: int = Field(default=200, ge=0, le=3000)

    # Student mastery. Every threshold is configurable so an institution can decide
    # what counts as evidence; the defaults are deliberately cautious.
    MASTERY_RECENCY_HALF_LIFE_DAYS: float = Field(default=30.0, ge=1.0, le=730.0)
    # Old evidence fades but never stops counting.
    MASTERY_RECENCY_FLOOR: float = Field(default=0.25, ge=0.0, le=1.0)
    # Distinct questions needed before confidence reaches 1.0.
    MASTERY_CONFIDENCE_QUESTIONS: int = Field(default=5, ge=1, le=50)
    # Below this many distinct questions nothing is claimed beyond "insufficient".
    MASTERY_MIN_DISTINCT_QUESTIONS: int = Field(default=2, ge=1, le=20)
    MASTERY_LEARNING_BELOW: float = Field(default=0.50, ge=0.0, le=1.0)
    MASTERY_DEVELOPING_BELOW: float = Field(default=0.70, ge=0.0, le=1.0)
    MASTERY_STRONG_AT: float = Field(default=0.85, ge=0.0, le=1.0)
    # A high score on thin evidence reports as proficient, never as strong.
    MASTERY_STRONG_CONFIDENCE: float = Field(default=0.6, ge=0.0, le=1.0)
    # Retention below this asks for a review.
    MASTERY_REVIEW_RETENTION: float = Field(default=0.7, ge=0.0, le=1.0)

    # Authentication
    JWT_SECRET_KEY: str = os.getenv("JWT_SECRET_KEY", "change_me")
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60
    # An open page renews its token while in use, so a teacher recording a long
    # class is not signed out mid-upload. Renewals stop this long after the
    # password was last typed.
    SESSION_MAX_HOURS: int = Field(default=12, ge=1, le=24 * 30)
    # Requests that spend AI capacity, per person (app/core/ai_allowance.py).
    AI_REQUESTS_PER_WINDOW: int = Field(default=40, ge=1, le=10000)
    AI_WINDOW_MINUTES: int = Field(default=10, ge=1, le=24 * 60)

    # Password recovery (app/services/password_reset.py). Links point at the
    # website, so this is its public address, without a trailing slash.
    PUBLIC_APP_URL: str = "http://localhost:5173"
    # A link someone asks for by email lasts this long; one an institution
    # administrator issues lasts longer, since it is passed on by hand.
    RESET_LINK_MINUTES: int = Field(default=60, ge=5, le=24 * 60)
    ADMIN_RESET_LINK_HOURS: int = Field(default=72, ge=1, le=24 * 14)
    # Outgoing email. With SMTP_HOST empty no email is sent and "Forgot your
    # password?" tells people to ask their institution administrator.
    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USERNAME: str = ""
    SMTP_PASSWORD: SecretStr = SecretStr("")
    SMTP_FROM: str = ""
    # starttls (port 587), ssl (port 465) or none (a local relay only).
    SMTP_SECURITY: Literal["starttls", "ssl", "none"] = "starttls"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

# Placeholders that have appeared in this project's examples. A server signing
# tokens with any of them lets anyone who has read the code forge a sign-in.
KNOWN_PLACEHOLDER_SECRETS = {"change_me", "changeme", "secret", "your-secret-key"}
MIN_SECRET_LENGTH = 32


def unsafe_settings(config: "Settings") -> list[str]:
    """Settings that make a running server unsafe, as sentences for the start-up log."""
    problems = []
    secret = config.JWT_SECRET_KEY or ""
    if secret.strip().lower() in KNOWN_PLACEHOLDER_SECRETS or len(secret) < MIN_SECRET_LENGTH:
        problems.append(
            "JWT_SECRET_KEY is missing, a placeholder, or shorter than "
            f"{MIN_SECRET_LENGTH} characters. Set it to a long random value, for example "
            "the output of: python -c \"import secrets; print(secrets.token_urlsafe(48))\"")
    if "*" in config.CORS_ORIGINS:
        problems.append(
            "CORS_ORIGINS contains \"*\". List the website's own address instead.")
    return problems


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()