"""Application configuration - environment variables only (see .env.example)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", populate_by_name=True
    )

    anthropic_api_key: str | None = None
    llm_model: str = "claude-sonnet-5-5"
    llm_max_tokens: int = 16000
    llm_effort: str = "medium"
    llm_refusal_fallback: bool = True
    mock_api_base_url: str = "http://localhost:8001"
    mock_latency_ms: int = 0
    mock_failure_rate: float = 0.0
    agent_max_steps: int = 8
    rag_top_k: int = 4
    rag_min_score: float = 0.3
    app_timezone: str = "Europe/Belgrade"
    log_level: str = "INFO"

    http_timeout_s: float = 5.0
    http_retries: int = 2
    http_backoff_s: float = 0.25

    chroma_dir: Path = Path("data/chroma")
    kb_dir: Path = Path("data/kb")
    traces_dir: Path = Path("data/traces")
    embedding_model: str = "all-MiniLM-L6-v2"

    # --- Serverless deployment (Vercel). Defaults keep the local / Docker behaviour. ---
    # "chroma": Chroma + sentence-transformers (local). "static": precomputed embeddings + ONNX encoder.
    rag_backend: Literal["chroma", "static"] = "chroma"
    rag_static_dir: Path = Path("data/kb_index")
    onnx_model_dir: Path = Path("data/models/all-MiniLM-L6-v2-onnx")
    # Serve the mock APIs inside the agent process instead of calling MOCK_API_BASE_URL.
    mock_api_inprocess: bool = False
    seed_dir: Path = Path("data/seed")
    # HTTP Basic password for every endpoint except /health; unset = no authentication.
    app_password: str | None = None
    # Upstash Redis REST endpoint for conversation storage; unset = in-memory.
    redis_rest_url: str | None = Field(
        default=None,
        validation_alias=AliasChoices("REDIS_REST_URL", "KV_REST_API_URL", "UPSTASH_REDIS_REST_URL"),
    )
    redis_rest_token: str | None = Field(
        default=None,
        validation_alias=AliasChoices("REDIS_REST_TOKEN", "KV_REST_API_TOKEN", "UPSTASH_REDIS_REST_TOKEN"),
    )
    conversation_ttl_s: int = 24 * 3600
    conversation_max_in_memory: int = 1000


@lru_cache
def get_settings() -> Settings:
    return Settings()
