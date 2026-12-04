"""Wire real dependencies (Neon, Groq, Jina) into the graph, with a Postgres checkpointer."""

from contextlib import contextmanager

from langgraph.checkpoint.postgres import PostgresSaver

from app.agent.graph import Deps, build_graph
from app.config import get_settings
from app.db import get_engine
from app.llm.groq import GroqClient
from app.models import Base
from app.rag.jina import JinaClient
from app.rag.store import Retriever, fetch_by_label


def plain_postgres_url() -> str:
    """The checkpointer uses psycopg directly, so it wants the plain 'postgresql://' URL."""
    return get_settings().database_url.get_secret_value().replace("postgres://", "postgresql://", 1)


def real_deps() -> Deps:
    engine = get_engine()
    Base.metadata.create_all(engine)  # make sure resolutions / credits / audit tables exist
    return Deps(engine=engine,
                make_llm=lambda budget: GroqClient(budget=budget),
                retriever=Retriever(engine, JinaClient()),
                fetch_label=lambda label: fetch_by_label(engine, label))


@contextmanager
def open_graph_pooled():
    """For the API server: a connection POOL, so several requests can use the checkpointer.
    Settings required by LangGraph's PostgresSaver: autocommit, no prepared statements
    (Neon's pooler does not support them), rows as dicts."""
    from psycopg.rows import dict_row
    from psycopg_pool import ConnectionPool

    deps = real_deps()
    with ConnectionPool(plain_postgres_url(), min_size=1, max_size=4, check=ConnectionPool.check_connection,
                        kwargs={"autocommit": True, "prepare_threshold": 0,
                                "row_factory": dict_row}) as pool:
        saver = PostgresSaver(pool)
        saver.setup()
        yield build_graph(deps, checkpointer=saver), deps


@contextmanager
def open_graph():
    """Yields (graph, deps). The checkpointer stores paused runs in Neon."""
    deps = real_deps()
    with PostgresSaver.from_conn_string(plain_postgres_url()) as saver:
        saver.setup()  # creates LangGraph's checkpoint tables the first time
        yield build_graph(deps, checkpointer=saver), deps
