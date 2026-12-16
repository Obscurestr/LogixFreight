"""Wiring: build the agent and its dependencies from settings (used by the API and the CLI)."""

from __future__ import annotations

import structlog

from agent.clients.mock_api import MockApiClient
from agent.config import Settings
from agent.llm import AnthropicLLM, LLMClient
from agent.loop import Agent
from agent.observability import Tracer
from agent.tools import build_registry
from agent.tools.registry import KnowledgeRetriever

log = structlog.get_logger(__name__)


def build_retriever(settings: Settings) -> KnowledgeRetriever | None:
    try:
        from agent.rag.retriever import HybridRetriever

        return HybridRetriever(
            settings.chroma_dir,
            settings.embedding_model,
            default_top_k=settings.rag_top_k,
            min_score=settings.rag_min_score,
        )
    except Exception as exc:  # missing index must not prevent the service from starting
        log.warning("knowledge_base_unavailable", error=str(exc), hint="run `make ingest`")
        return None


def build_agent(settings: Settings, llm: LLMClient | None = None) -> Agent:
    api = MockApiClient(
        settings.mock_api_base_url,
        timeout_s=settings.http_timeout_s,
        retries=settings.http_retries,
        backoff_s=settings.http_backoff_s,
    )
    llm = llm or AnthropicLLM(
        model=settings.llm_model,
        max_tokens=settings.llm_max_tokens,
        effort=settings.llm_effort,
        refusal_fallback=settings.llm_refusal_fallback,
        api_key=settings.anthropic_api_key,
    )
    return Agent(
        llm=llm,
        registry=build_registry(),
        settings=settings,
        api=api,
        retriever=build_retriever(settings),
        tracer=Tracer(settings.traces_dir),
    )
