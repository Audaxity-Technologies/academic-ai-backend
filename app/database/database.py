from sqlalchemy import create_engine

from app.core.config import settings


# Without a connect timeout an unreachable PostgreSQL server makes every request
# (and the health check) hang on the operating system's TCP timeout, often minutes.
_connect_args = (
    {"connect_timeout": 5}
    if settings.DATABASE_URL.startswith("postgresql")
    else {}
)

# Pool sizes are stated rather than inherited. SQLAlchemy's defaults (5 + 10)
# are per process; with several API workers and a lecture worker they multiply,
# and the limit they run into is PostgreSQL's `max_connections`, not anything
# this application would report clearly.
_pool_args = (
    {"pool_size": settings.DB_POOL_SIZE,
     "max_overflow": settings.DB_MAX_OVERFLOW}
    if not settings.DATABASE_URL.startswith("sqlite")
    else {}
)

engine = create_engine(
    settings.DATABASE_URL,
    pool_pre_ping=True,
    connect_args=_connect_args,
    **_pool_args,
)
