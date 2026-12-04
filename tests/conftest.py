"""Shared test helpers."""

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.pool import StaticPool

from app.models import Base


def make_sqlite_engine():
    """In-memory SQLite that ENFORCES foreign keys, like Postgres does.

    SQLite ignores foreign keys unless you switch them on per connection. Without this,
    tests pass on SQLite but the same code fails on Neon (which is what happened in Step 6b).
    """
    # An in-memory SQLite database lives inside ONE connection. FastAPI runs endpoints in worker
    # threads, and by default each thread would get its own new (empty!) in-memory database.
    # StaticPool = every thread shares the same single connection, so all see the same data.
    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_conn, _record):
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    return engine


@pytest.fixture
def engine():
    eng = make_sqlite_engine()
    Base.metadata.create_all(eng)
    return eng
