from sqlalchemy import create_engine

from app.core.config import settings


# Without a connect timeout an unreachable PostgreSQL server makes every request
# (and the health check) hang on the operating system's TCP timeout, often minutes.
_connect_args = (
    {"connect_timeout": 5}
    if settings.DATABASE_URL.startswith("postgresql")
    else {}
)

engine = create_engine(
    settings.DATABASE_URL,
    pool_pre_ping=True,
    connect_args=_connect_args,
)
