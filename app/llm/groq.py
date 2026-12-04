"""Groq LLM client with strict structured outputs, retries, model fallback and a token budget.

We ask for a Pydantic model; Groq's strict JSON-schema mode (constrained decoding) makes the
model's output always parse into that schema, so we never "parse and pray".
"""

import json
import logging
import time
from typing import TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from app.config import get_settings

log = logging.getLogger(__name__)
URL = "https://api.groq.com/openai/v1/chat/completions"
RETRY_STATUS = {429, 500, 502, 503, 504}
MAX_WAIT_S = 20.0
T = TypeVar("T", bound=BaseModel)


class LLMError(RuntimeError):
    """The LLM call failed on every model, or the response was unusable."""


class BudgetExceeded(LLMError):
    """This run already used its token budget: stop and hand over to a human."""


def strict_schema(model: type[BaseModel]) -> dict:
    """Pydantic schema -> what Groq strict mode requires: every field required,
    additionalProperties false on every object, no 'default'/'title' noise."""
    schema = model.model_json_schema()

    def fix(node):
        if isinstance(node, dict):
            node.pop("title", None)
            node.pop("default", None)
            if node.get("type") == "object" and "properties" in node:
                node["additionalProperties"] = False
                node["required"] = list(node["properties"])
            for v in node.values():
                fix(v)
        elif isinstance(node, list):
            for v in node:
                fix(v)

    fix(schema)
    return schema


class GroqClient:
    def __init__(self, api_key: str | None = None, http: httpx.Client | None = None,
                 max_retries: int = 2, backoff_s: float = 2.0, budget: int | None = None):
        s = get_settings()
        key = api_key or s.groq_api_key.get_secret_value()
        if not key:
            raise LLMError("GROQ_API_KEY is empty: add it to .env")
        self.models = [s.llm_model, s.llm_fallback_model]
        self.reasoning_effort = s.llm_reasoning_effort
        self.http = http or httpx.Client(timeout=s.llm_timeout_s)
        self.headers = {"Authorization": f"Bearer {key}"}
        self.max_retries, self.backoff_s = max_retries, backoff_s
        self.budget = budget or s.llm_max_tokens_per_run
        self.tokens_used = 0
        self.calls: list[dict] = []   # model, tokens, seconds per call: for the audit trail

    def _wait_time(self, r: httpx.Response, attempt: int) -> float:
        try:  # Groq says how long to wait on 429
            return min(float(r.headers.get("retry-after", "")), MAX_WAIT_S)
        except ValueError:
            return min(self.backoff_s * 2 ** attempt, MAX_WAIT_S)

    def _call_model(self, model: str, payload: dict) -> dict:
        for attempt in range(self.max_retries + 1):
            try:
                r = self.http.post(URL, json={**payload, "model": model}, headers=self.headers)
            except httpx.TransportError as exc:
                if attempt == self.max_retries:
                    raise LLMError(f"{model}: network error {exc}") from exc
                time.sleep(self.backoff_s * 2 ** attempt)
                continue
            if r.status_code == 200:
                return r.json()
            if r.status_code in (401, 403):
                raise LLMError("Groq rejected the API key (check GROQ_API_KEY)")
            if r.status_code not in RETRY_STATUS or attempt == self.max_retries:
                raise LLMError(f"{model}: HTTP {r.status_code} {r.text[:200]}")
            time.sleep(self._wait_time(r, attempt))
        raise LLMError(f"{model}: retries exhausted")

    def structured(self, system: str, user: str, schema: type[T], step: str,
                   max_tokens: int = 1500) -> T:
        """Ask for a reply that fits `schema`. Tries the main model, then the fallback."""
        if self.tokens_used >= self.budget:
            raise BudgetExceeded(f"token budget {self.budget} used up before step '{step}'")
        payload = {
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": 0,  # same input -> (nearly) same output: easier to test and audit
            "include_reasoning": False,  # we only need the answer, not the model's thinking
            "max_completion_tokens": max_tokens,
            "response_format": {"type": "json_schema", "json_schema": {
                "name": schema.__name__, "strict": True, "schema": strict_schema(schema)}},
        }
        if self.reasoning_effort:
            payload["reasoning_effort"] = self.reasoning_effort
        errors = []
        for model in self.models:
            started = time.time()
            try:
                body = self._call_model(model, payload)
                used = body.get("usage", {}).get("total_tokens", 0)
                self.tokens_used += used
                self.calls.append({"step": step, "model": model, "tokens": used,
                                   "seconds": round(time.time() - started, 2)})
                content = body["choices"][0]["message"]["content"]
                return schema.model_validate(json.loads(content))
            except (LLMError, ValidationError, json.JSONDecodeError, KeyError) as exc:
                if isinstance(exc, LLMError) and "API key" in str(exc):
                    raise
                log.warning("step %s: model %s failed: %s", step, model, exc)
                errors.append(f"{model}: {exc}")
        raise LLMError(f"step '{step}' failed on all models: {errors}")
