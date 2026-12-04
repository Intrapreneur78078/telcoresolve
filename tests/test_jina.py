"""Retry/failure behaviour tested with a fake HTTP server (no network, no real key)."""

import httpx
import pytest

from app.rag.jina import JinaClient, JinaError


def client_with(responses: list[httpx.Response]) -> tuple[JinaClient, list]:
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return responses[min(len(calls), len(responses)) - 1]

    http = httpx.Client(base_url="https://fake", transport=httpx.MockTransport(handler))
    return JinaClient(api_key="test", http=http, backoff_s=0), calls


def embed_ok(n: int) -> httpx.Response:
    return httpx.Response(200, json={"data": [{"index": i, "embedding": [0.1, 0.2]} for i in range(n)],
                                     "usage": {"total_tokens": 7}})


def test_retries_rate_limit_then_succeeds():
    client, calls = client_with([httpx.Response(429), httpx.Response(503), embed_ok(2)])
    assert len(client.embed(["a", "b"], task="retrieval.passage")) == 2
    assert len(calls) == 3 and client.tokens_used == 7


def test_bad_key_fails_immediately_without_retry():
    client, calls = client_with([httpx.Response(401)])
    with pytest.raises(JinaError, match="API key"):
        client.embed(["a"], task="retrieval.query")
    assert len(calls) == 1


def test_out_of_credit_is_clear():
    client, _ = client_with([httpx.Response(402)])
    with pytest.raises(JinaError, match="allowance"):
        client.embed(["a"], task="retrieval.query")


def test_gives_up_after_max_retries():
    client, calls = client_with([httpx.Response(500)])
    with pytest.raises(JinaError):
        client.embed(["a"], task="retrieval.query")
    assert len(calls) == 4  # first try + 3 retries


def test_rerank_parses_results():
    body = {"results": [{"index": 2, "relevance_score": 0.9}, {"index": 0, "relevance_score": 0.1}]}
    client, _ = client_with([httpx.Response(200, json=body)])
    hits = client.rerank("q", ["x", "y", "z"], top_n=2)
    assert [(h.index, h.score) for h in hits] == [(2, 0.9), (0, 0.1)]
