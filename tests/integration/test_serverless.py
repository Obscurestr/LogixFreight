"""Serverless deployment pieces: Redis conversation store, password, in-process mocks, static vectors."""

from __future__ import annotations

import base64
import json
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pytest

from agent.clients.mock_api import MockApiClient
from agent.config import Settings
from agent.llm import LLMResponse, ScriptedLLM, text_response, tool_response
from agent.loop import Agent
from agent.main import create_app, password_matches
from agent.memory import (
    Conversation,
    ConversationStoreError,
    PendingConfirmation,
    RedisConversationStore,
    Turn,
)
from agent.observability import Tracer
from agent.rag.retriever import StaticVectorIndex
from agent.service import build_api_client, build_conversation_store
from agent.tools import build_registry
from mock_apis.chaos import ChaosConfig
from mock_apis.main import create_app as create_mock_app
from mock_apis.store import Store

INCIDENT = {
    "tracking_id": "LG10000017",
    "reason": "SLA breached",
    "severity": "HIGH",
    "summary": "EXPRESS shipment 36h late.",
}


class FakeUpstash:
    """Minimal Upstash REST API: POST / with a JSON command array, answers {"result": ...}."""

    def __init__(self) -> None:
        self.data: dict[str, str] = {}
        self.ttl: dict[str, int] = {}
        self.fail = False
        self.auth: list[str | None] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.auth.append(request.headers.get("authorization"))
        if self.fail:
            return httpx.Response(503, text="unavailable")
        cmd = json.loads(request.content)
        if cmd[0] == "GET":
            return httpx.Response(200, json={"result": self.data.get(cmd[1])})
        if cmd[0] == "SET":
            self.data[cmd[1]] = cmd[2]
            if len(cmd) >= 5 and cmd[3] == "EX":
                self.ttl[cmd[1]] = int(cmd[4])
            return httpx.Response(200, json={"result": "OK"})
        return httpx.Response(200, json={"error": f"ERR unknown command {cmd[0]}"})

    def store(self) -> RedisConversationStore:
        return RedisConversationStore(
            "https://redis.example", "tok", ttl_s=60, transport=httpx.MockTransport(self.handler)
        )


@pytest.fixture
def upstash() -> FakeUpstash:
    return FakeUpstash()


# --- conversation serialisation and the Redis store -------------------------------------------------


def test_conversation_json_round_trip() -> None:
    conv = Conversation("abc")
    conv.messages.append({"role": "user", "content": [{"type": "text", "text": "hi"}]})
    conv.turns.append(Turn(role="user", text="hi", tool_calls=[{"name": "x"}]))
    conv.pending_confirmation = PendingConfirmation("create_incident", "LG10000017", {"severity": "HIGH"})
    back = Conversation.from_json(conv.to_json())
    assert back == conv


async def test_redis_store_saves_with_ttl_and_loads(upstash: FakeUpstash) -> None:
    store = upstash.store()
    conv = await store.get_or_create(None)
    assert conv.conversation_id and await store.get(conv.conversation_id) is None
    conv.turns.append(Turn(role="user", text="hello"))
    await store.save(conv)
    key = RedisConversationStore.KEY_PREFIX + conv.conversation_id
    assert upstash.ttl[key] == 60 and upstash.auth[-1] == "Bearer tok"
    loaded = await store.get_or_create(conv.conversation_id)
    assert loaded == conv
    await store.aclose()


async def test_redis_store_errors_are_typed(upstash: FakeUpstash) -> None:
    store = upstash.store()
    upstash.fail = True
    with pytest.raises(ConversationStoreError):
        await store.get("x")
    upstash.fail = False
    with pytest.raises(ConversationStoreError, match="unknown command"):
        await store._command("DEL", "x")
    await store.aclose()


def test_store_selection_from_settings(settings: Settings) -> None:
    assert build_conversation_store(settings).backend == "memory"
    redis = settings.model_copy(update={"redis_rest_url": "https://r.example", "redis_rest_token": "t"})
    assert build_conversation_store(redis).backend == "redis"


def test_settings_accept_vercel_kv_variable_names(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KV_REST_API_URL", "https://kv.example")
    monkeypatch.setenv("KV_REST_API_TOKEN", "kv-token")
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert s.redis_rest_url == "https://kv.example" and s.redis_rest_token == "kv-token"


# --- agents on different instances share the conversation -------------------------------------------


@pytest.fixture
async def make_instance(
    store: Store, settings: Settings, tmp_path: Path
) -> AsyncIterator[Callable[..., Agent]]:
    """Each call builds a separate Agent (a separate serverless instance) on the same mock data."""
    agents: list[Agent] = []

    def factory(conversations: Any, *responses: LLMResponse) -> Agent:
        mock_app = create_mock_app(store=store, chaos=ChaosConfig())
        api = MockApiClient("http://mock", transport=httpx.ASGITransport(app=mock_app), backoff_s=0.0)
        agent = Agent(
            llm=ScriptedLLM(list(responses)),
            registry=build_registry(),
            settings=settings,
            api=api,
            conversations=conversations,
            tracer=Tracer(tmp_path / "traces"),
            now=lambda: store.now,
        )
        agents.append(agent)
        return agent

    yield factory
    for a in agents:
        await a.aclose()


async def test_confirmation_survives_a_different_instance(
    make_instance: Callable[..., Agent], upstash: FakeUpstash, store: Store
) -> None:
    first = make_instance(
        upstash.store(),
        tool_response(("check_delay", {"tracking_id": "LG10000017"})),
        tool_response(("create_incident", INCIDENT)),
        text_response("Proposed. Confirm?"),
    )
    proposed = await first.run("Open an incident for LG10000017", role="operator")
    assert proposed.pending_confirmation is not None and store.incidents == []

    # The model on the second instance tries to change the severity: the stored arguments win.
    second = make_instance(
        upstash.store(),
        tool_response(("create_incident", {**INCIDENT, "severity": "LOW"})),
        text_response("Created."),
    )
    done = await second.run("yes", proposed.conversation_id, role="operator")
    assert len(store.incidents) == 1 and store.incidents[0].severity == "HIGH"
    assert done.pending_confirmation is None
    history = await upstash.store().get(proposed.conversation_id)
    assert history is not None and [t.role for t in history.turns] == ["user", "assistant"] * 2


async def test_save_failure_still_returns_the_answer(
    make_instance: Callable[..., Agent], upstash: FakeUpstash
) -> None:
    store = upstash.store()
    agent = make_instance(store, text_response("Hello."))
    original = store.save

    async def broken_save(conv: Conversation) -> None:
        upstash.fail = True
        await original(conv)

    store.save = broken_save  # type: ignore[method-assign]
    result = await agent.run("hi")
    assert result.answer == "Hello."


# --- HTTP layer: password and storage errors -------------------------------------------------------


def basic(password: str, user: str = "ops") -> dict[str, str]:
    token = base64.b64encode(f"{user}:{password}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


def test_password_matches() -> None:
    assert password_matches(basic("s3cret")["Authorization"], "s3cret")
    assert password_matches(basic("s3cret", user="")["Authorization"], "s3cret")
    for header in (None, "", "Bearer s3cret", "Basic !!!", basic("wrong")["Authorization"], "Basic czNjcmV0"):
        assert not password_matches(header, "s3cret")


async def test_password_protects_everything_but_health(
    make_instance: Callable[..., Agent], upstash: FakeUpstash
) -> None:
    agent = make_instance(upstash.store(), text_response("Hi."))
    app = create_app(agent=agent, app_password="s3cret")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://agent") as client:
        for method, path in (("GET", "/"), ("POST", "/chat"), ("POST", "/chat/stream"), ("GET", "/docs")):
            resp = await client.request(method, path, json={"message": "hi"})
            assert resp.status_code == 401, path
            assert resp.headers["www-authenticate"].startswith("Basic")
        assert (await client.post("/chat", json={"message": "hi"}, headers=basic("nope"))).status_code == 401
        ok = await client.post("/chat", json={"message": "hi"}, headers=basic("s3cret"))
        assert ok.status_code == 200 and ok.json()["answer"] == "Hi."
        health = await client.get("/health")
        assert health.status_code == 200 and health.json()["conversation_store"] == "redis"


async def test_storage_outage_is_a_503(make_instance: Callable[..., Agent], upstash: FakeUpstash) -> None:
    agent = make_instance(upstash.store(), text_response("Hi."))
    upstash.fail = True
    app = create_app(agent=agent)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://agent") as client:
        # A new conversation needs no read; continuing one does, and that read fails.
        resp = await client.post("/chat", json={"message": "hi", "conversation_id": "abc"})
        assert resp.status_code == 503 and "temporarily unavailable" in resp.json()["detail"]
        assert (await client.get("/conversations/abc")).status_code == 503


# --- in-process mock APIs, static vectors, tracing ---------------------------------------------------


async def test_inprocess_mock_api_anchored_to_the_hour(settings: Settings, seed_dir: Path) -> None:
    """Two instances (two in-process mock APIs) started within the same hour serve identical data."""
    cfg = settings.model_copy(update={"mock_api_inprocess": True, "seed_dir": seed_dir})
    first, second = build_api_client(cfg), build_api_client(cfg)
    try:
        assert (await first.get("/health")).ok
        a = await first.get("/v1/shipments/LG10000042/events")
        b = await second.get("/v1/shipments/LG10000042/events")
        assert a.ok and a.data["events"] and a.data == b.data
        latest = datetime.fromisoformat(a.data["events"][-1]["timestamp"])
        assert latest <= datetime.now(UTC)
    finally:
        await first.aclose()
        await second.aclose()


class FakeEncoder:
    def __init__(self, vectors: dict[str, list[float]]) -> None:
        self.vectors = vectors

    def encode(self, texts: list[str]) -> Any:
        return np.array([self.vectors[t] for t in texts], dtype=np.float32)


def test_static_vector_index_ranks_and_filters() -> None:
    matrix = np.array([[1, 0], [0.6, 0.8], [0, 1]], dtype=np.float32)
    index = StaticVectorIndex(
        ["a", "b", "c"], ["policy", "carrier", "carrier"], matrix, FakeEncoder({"q": [1.0, 0.0]})
    )
    assert [cid for cid, _ in index.query("q", 3, None)] == ["a", "b", "c"]
    hits = index.query("q", 1, "carrier")
    assert hits == [("b", pytest.approx(0.6))]


def test_tracer_survives_read_only_location(tmp_path: Path) -> None:
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("x")
    tracer = Tracer(blocker / "traces")
    tracer.record("c1", "user_message", message="hi")  # must not raise
    tracer.record("c1", "user_message", message="again")
