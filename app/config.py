"""All settings for TelcoResolve, read from environment variables (or a local .env file).

Every other module imports `get_settings()` instead of reading os.environ directly,
so there is exactly one place that knows where configuration comes from.
"""

from functools import lru_cache

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",          # local development: read secrets from .env
        env_file_encoding="utf-8",
        extra="ignore",           # unknown variables in .env are ignored, not an error
    )

    # --- Secrets (required: the app refuses to start without them) ---
    groq_api_key: SecretStr
    jina_api_key: SecretStr
    database_url: SecretStr

    # --- Models (safe defaults, can be changed without touching code) ---
    llm_model: str = "openai/gpt-oss-120b"
    llm_fallback_model: str = "openai/gpt-oss-20b"   # smaller, also supports strict JSON
    llm_timeout_s: float = 60.0
    llm_reasoning_effort: str = "low"   # gpt-oss thinks before answering; "low" = faster, cheaper
    llm_max_tokens_per_run: int = Field(default=20_000, ge=1000)  # budget per complaint
    embedding_model: str = "jina-embeddings-v3"
    embedding_dim: int = 1024
    rerank_model: str = "jina-reranker-v2-base-multilingual"

    # --- API ---
    api_key: SecretStr = SecretStr("")  # if set, write endpoints require header X-API-Key
    demo_mode: bool = True  # allows POST /v1/admin/reset-demo. Set DEMO_MODE=false in real use

    # --- Business rules ---
    auto_approve_limit_usd: float = Field(default=10.0, ge=0)

    # --- Retrieval ---
    retrieve_top_k: int = Field(default=10, ge=1)   # candidates sent to the reranker
    keyword_weight: float = Field(default=0.3, ge=0)  # keyword list's weight in RRF (vector = 1.0)
    rerank_top_n: int = Field(default=5, ge=1)      # kept after reranking


@lru_cache
def get_settings() -> Settings:
    """Build Settings once and reuse it (reading .env on every call would be wasteful)."""
    return Settings()
