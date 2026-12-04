"""Shared test helpers."""

import pytest
from sqlalchemy import create_engine, event

from app.models import Base


def make_sqlite_engine():
    """In-memory SQLite that ENFORCES foreign keys, like Postgres does.

    SQLite ignores foreign keys unless you switch them on per connection. Without this,
    tests pass on SQLite but the same code fails on Neon (which is what happened in Step 6b).
    """
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_conn, _record):
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    return engine


@pytest.fixture
def engine():
    eng = make_sqlite_engine()
    Base.metadata.create_all(eng)
    return eng
