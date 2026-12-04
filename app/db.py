"""Database connection. One engine for the whole app, created from DATABASE_URL."""

from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings


def normalize_url(url: str) -> str:
    """Neon gives 'postgresql://...'; SQLAlchemy needs to know we use the psycopg (v3) driver."""
    if url.startswith("postgres://"):
        url = "postgresql://" + url.removeprefix("postgres://")
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url.removeprefix("postgresql://")
    return url


@lru_cache
def get_engine() -> Engine:
    url = normalize_url(get_settings().database_url.get_secret_value())
    return create_engine(
        url,
        pool_pre_ping=True,   # Neon sleeps when idle: test a connection before using it
        pool_size=3,          # small pool: free tier, tiny server
        max_overflow=2,
        pool_recycle=300,     # drop connections older than 5 minutes
    )


@contextmanager
def session_scope(engine: Engine | None = None) -> Iterator[Session]:
    """Open a session, commit if everything worked, roll back if anything failed."""
    factory = sessionmaker(bind=engine or get_engine(), expire_on_commit=False)
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
