"""Small client for Jina's embeddings and reranker APIs.

Production behaviour built in:
  - timeouts on every call (a hung API must not hang our agent),
  - retries with growing waits for temporary errors (429 rate limit, 5xx),
  - NO retry for errors that will never fix themselves (401 bad key, 402 out of credit),
  - batching (many texts per request) to stay under the requests-per-minute limit,
  - token usage counted, so we can watch our free allowance.
"""

import time
from dataclasses import dataclass

import httpx

from app.config import get_settings

BASE_URL = "https://api.jina.ai/v1"
RETRY_STATUS = {429, 500, 502, 503, 504}
BATCH_SIZE = 32


class JinaError(RuntimeError):
    """A Jina call failed and retrying will not help (or retries ran out)."""


@dataclass
class RerankHit:
    index: int     # position in the list of documents we sent
    score: float   # relevance score, higher = more relevant


class JinaClient:
    def __init__(self, api_key: str | None = None, http: httpx.Client | None = None,
                 max_retries: int = 3, backoff_s: float = 2.0):
        s = get_settings()
        key = api_key or s.jina_api_key.get_secret_value()
        if not key:
            raise JinaError("JINA_API_KEY is empty: add it to .env")
        self.embedding_model, self.dim, self.rerank_model = (
            s.embedding_model, s.embedding_dim, s.rerank_model)
        self.http = http or httpx.Client(base_url=BASE_URL, timeout=30)
        self.headers = {"Authorization": f"Bearer {key}"}
        self.max_retries, self.backoff_s = max_retries, backoff_s
        self.tokens_used = 0

    def _post(self, path: str, payload: dict) -> dict:
        for attempt in range(self.max_retries + 1):
            try:
                r = self.http.post(path, json=payload, headers=self.headers)
            except httpx.TransportError as exc:          # network down, timeout, DNS...
                if attempt == self.max_retries:
                    raise JinaError(f"network error calling {path}: {exc}") from exc
            else:
                if r.status_code == 200:
                    body = r.json()
                    self.tokens_used += body.get("usage", {}).get("total_tokens", 0)
                    return body
                if r.status_code in (401, 403):
                    raise JinaError("Jina rejected the API key (check JINA_API_KEY)")
                if r.status_code == 402:
                    raise JinaError("Jina free token allowance used up (402)")
                if r.status_code not in RETRY_STATUS or attempt == self.max_retries:
                    raise JinaError(f"{path} failed: HTTP {r.status_code} {r.text[:200]}")
            time.sleep(self.backoff_s * 2 ** attempt)  # 2s, 4s, 8s
        raise JinaError(f"{path} failed after retries")  # not reached; keeps type checkers happy

    def embed(self, texts: list[str], task: str) -> list[list[float]]:
        """task = 'retrieval.passage' for documents, 'retrieval.query' for search questions."""
        vectors: list[list[float]] = []
        for i in range(0, len(texts), BATCH_SIZE):
            body = self._post("/embeddings", {
                "model": self.embedding_model, "task": task, "dimensions": self.dim,
                "normalized": True, "input": texts[i:i + BATCH_SIZE],
            })
            data = sorted(body["data"], key=lambda d: d["index"])
            vectors.extend(d["embedding"] for d in data)
        if len(vectors) != len(texts):
            raise JinaError(f"expected {len(texts)} embeddings, got {len(vectors)}")
        return vectors

    def rerank(self, query: str, documents: list[str], top_n: int) -> list[RerankHit]:
        body = self._post("/rerank", {
            "model": self.rerank_model, "query": query, "documents": documents,
            "top_n": min(top_n, len(documents)), "return_documents": False,
        })
        return [RerankHit(index=r["index"], score=r["relevance_score"]) for r in body["results"]]
