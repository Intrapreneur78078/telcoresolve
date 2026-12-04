"""Try a search from the command line.
Run: uv run python scripts/search.py "I was charged twice this month" [mode]
mode: vector | keyword | hybrid | hybrid+rerank (default)"""

import sys

from app.db import get_engine
from app.rag.jina import JinaClient
from app.rag.store import Retriever

query = sys.argv[1]
mode = sys.argv[2] if len(sys.argv) > 2 else "hybrid+rerank"
result = Retriever(get_engine(), JinaClient()).search(query, mode=mode)
print(f"mode={result.mode} degraded={result.degraded} {result.notes}")
for h in result.hits:
    body = h.text.split("\n", 1)[-1].replace("\n", " ")
    print(f"  {h.score:.4f}  [{h.label}]  {body[:110]}")
