import json
from typing import Literal

import httpx
import pytest
from pydantic import BaseModel, ConfigDict

from app.llm.groq import BudgetExceeded, GroqClient, LLMError, strict_schema


class Demo(BaseModel):
    model_config = ConfigDict(extra="forbid")
    issue: Literal["a", "b"]
    amount: float | None


def reply(obj: dict, tokens: int = 50) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(obj)}}],
                                     "usage": {"total_tokens": tokens}})


def client(handler, **kw) -> GroqClient:
    return GroqClient(api_key="test", http=httpx.Client(transport=httpx.MockTransport(handler)),
                      backoff_s=0, **kw)


def test_strict_schema_rules():
    s = strict_schema(Demo)
    assert s["additionalProperties"] is False
    assert s["required"] == ["issue", "amount"]       # optional field still listed as required
    assert "title" not in json.dumps(s)


def test_parses_structured_reply_and_counts_tokens():
    c = client(lambda req: reply({"issue": "a", "amount": 12.0}))
    out = c.structured("sys", "user", Demo, step="test")
    assert out.issue == "a" and c.tokens_used == 50 and c.calls[0]["step"] == "test"


def test_falls_back_to_second_model_when_first_is_down():
    models_tried = []

    def handler(req):
        model = json.loads(req.content)["model"]
        models_tried.append(model)
        if model == c.models[0]:
            return httpx.Response(503)
        return reply({"issue": "b", "amount": None})

    c = client(handler, max_retries=1)
    assert c.structured("s", "u", Demo, step="t").issue == "b"
    assert models_tried == [c.models[0], c.models[0], c.models[1]]  # 2 tries, then fallback


def test_invalid_json_from_model_triggers_fallback():
    calls = []

    def handler(req):
        calls.append(1)
        return reply({"issue": "zzz", "amount": 1}) if len(calls) == 1 else reply(
            {"issue": "a", "amount": 1})

    assert client(handler).structured("s", "u", Demo, step="t").issue == "a"


def test_bad_key_stops_immediately():
    with pytest.raises(LLMError, match="API key"):
        client(lambda req: httpx.Response(401)).structured("s", "u", Demo, step="t")


def test_budget_stops_the_run():
    c = client(lambda req: reply({"issue": "a", "amount": 1}, tokens=900), budget=1000)
    c.structured("s", "u", Demo, step="one")
    c.structured("s", "u", Demo, step="two")        # 1800 used now
    with pytest.raises(BudgetExceeded):
        c.structured("s", "u", Demo, step="three")
