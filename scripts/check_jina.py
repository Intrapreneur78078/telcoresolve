"""Live check of the Jina key and models. Run: uv run python scripts/check_jina.py"""

from app.rag.jina import JinaClient

client = JinaClient()
docs = [
    "Credits for service will be issued no later than the customer's next billing cycle.",
    "Cable operators must keep a local, toll-free telephone line during business hours.",
    "Cramming is placing unauthorized charges on a telephone bill.",
]
vecs = client.embed(docs, task="retrieval.passage")
print(f"Embedding model: {client.embedding_model} -> {len(vecs)} vectors of {len(vecs[0])} numbers")

query = "when will my outage credit show up on my bill?"
for hit in client.rerank(query, docs, top_n=3):
    print(f"  score {hit.score:.3f}  {docs[hit.index][:70]}")
print(f"Tokens used by this check: {client.tokens_used}")
