"""Embed all knowledge chunks with Jina and store them in Neon.
Run: uv run python scripts/build_index.py"""

from app.db import get_engine
from app.rag.jina import JinaClient
from app.rag.store import build_index

jina = JinaClient()
n = build_index(get_engine(), jina)
print(f"Indexed {n} chunks into knowledge_chunks (Jina tokens used: {jina.tokens_used:,})")
