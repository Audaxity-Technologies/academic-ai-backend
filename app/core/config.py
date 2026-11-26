from functools import lru_cache
from typing import Literal
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


BASE_DIR = Path(__file__).resolve().parents[2]


import os

class Settings(BaseSettings):
    # Application
    APP_NAME: str = "Academic AI API"
    APP_VERSION: str = "1.0.0"
    DEBUG: bool = False

    # Database
    DATABASE_URL: str = os.getenv("DATABASE_URL", "sqlite:///./test.db")

    CORS_ORIGINS: list[str] = ["*", "http://localhost:5173", "http://127.0.0.1:5173"]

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

    OPENALEX_API_KEY: SecretStr | None = None
    CROSSREF_MAILTO: str | None = None

    # Authentication
    JWT_SECRET_KEY: str = os.getenv("JWT_SECRET_KEY", "change_me")
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()