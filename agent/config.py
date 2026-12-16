"""Application configuration - environment variables only (see .env.example)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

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


@lru_cache
def get_settings() -> Settings:
    return Settings()
