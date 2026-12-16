"""Wiring: build the agent and its dependencies from settings (used by the API and the CLI)."""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import structlog

from agent.clients.mock_api import MockApiClient
from agent.config import Settings
from agent.llm import AnthropicLLM, LLMClient
from agent.loop import Agent
from agent.memory import ConversationStore, InMemoryConversationStore, RedisConversationStore
from agent.observability import Tracer
from agent.tools import build_registry
from agent.tools.registry import KnowledgeRetriever

log = structlog.get_logger(__name__)


def build_retriever(settings: Settings) -> KnowledgeRetriever | None:
    try:
        from agent.rag.retriever import HybridRetriever

        if settings.rag_backend == "static":
            return HybridRetriever.from_static(
                settings.rag_static_dir,
                model_dir=settings.onnx_model_dir,
                default_top_k=settings.rag_top_k,
                min_score=settings.rag_min_score,
            )
        return HybridRetriever.from_chroma(
            settings.chroma_dir,
            settings.embedding_model,
            default_top_k=settings.rag_top_k,
            min_score=settings.rag_min_score,
        )
    except Exception as exc:  # missing index must not prevent the service from starting
        log.warning("knowledge_base_unavailable", error=str(exc), hint="run `make ingest`")
        return None


INPROCESS_MOCK_URL = "http://mock-api.internal"


def build_api_client(settings: Settings) -> MockApiClient:
    transport: httpx.AsyncBaseTransport | None = None
    base_url = settings.mock_api_base_url
    if settings.mock_api_inprocess:
        from mock_apis.chaos import ChaosConfig
        from mock_apis.main import create_app as create_mock_app
        from mock_apis.store import Store

        # Anchor the seed offsets to the start of the current UTC hour, so every serverless instance
        # started within the same hour serves identical timestamps (classifications are stable for
        # well over an hour of drift).
        anchor = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
        mock_app = create_mock_app(
            store=Store(settings.seed_dir, now=anchor),
            chaos=ChaosConfig(
                latency_ms=settings.mock_latency_ms,
                failure_rate=min(max(settings.mock_failure_rate, 0.0), 1.0),
            ),
        )
        transport = httpx.ASGITransport(app=mock_app)
        base_url = INPROCESS_MOCK_URL
    return MockApiClient(
        base_url,
        timeout_s=settings.http_timeout_s,
        retries=settings.http_retries,
        backoff_s=settings.http_backoff_s,
        transport=transport,
    )


def build_conversation_store(settings: Settings) -> ConversationStore:
    if settings.redis_rest_url and settings.redis_rest_token:
        return RedisConversationStore(
            settings.redis_rest_url, settings.redis_rest_token, ttl_s=settings.conversation_ttl_s
        )
    return InMemoryConversationStore(
        max_items=settings.conversation_max_in_memory, ttl_s=settings.conversation_ttl_s
    )


def build_agent(settings: Settings, llm: LLMClient | None = None) -> Agent:
    api = build_api_client(settings)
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
        conversations=build_conversation_store(settings),
        tracer=Tracer(settings.traces_dir),
    )
