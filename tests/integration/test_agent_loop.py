"""Agent loop + API with a scripted (mock) LLM - no ANTHROPIC_API_KEY needed."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from agent.clients.mock_api import MockApiClient
from agent.config import Settings
from agent.llm import LLMResponse, LLMUnavailableError, ScriptedLLM, text_response, tool_response
from agent.loop import STEP_LIMIT_NOTE, Agent
from agent.main import create_app
from agent.observability import Tracer
from agent.tools import build_registry
from mock_apis.chaos import ChaosConfig
from mock_apis.main import create_app as create_mock_app
from mock_apis.store import Store

INCIDENT = {
    "tracking_id": "LG10000017",
    "reason": "SLA breached by 36h",
    "severity": "HIGH",
    "summary": "Late",
}


class FakeRetriever:
    def search(self, query: str, top_k: int | None = None, category: str | None = None) -> dict[str, Any]:
        return {
            "results": [
                {
                    "source": "sla-policy.md",
                    "doc_id": "sla-policy",
                    "title": "Delivery SLA Policy",
                    "section": "Delivery windows by region > Regional",
                    "category": "policy",
                    "text": "EXPRESS: 2 business days.",
                    "score": 0.03,
                }
            ]
        }

    def count(self) -> int:
        return 1


AgentFactory = Callable[..., Agent]


@pytest.fixture
async def make_agent(
    store: Store, chaos: ChaosConfig, settings: Settings, tmp_path: Path
) -> AsyncIterator[AgentFactory]:
    clients: list[MockApiClient] = []

    def factory(*responses: LLMResponse, max_steps: int = 8, retriever: Any = None) -> Agent:
        mock_app = create_mock_app(store=store, chaos=chaos)
        api = MockApiClient("http://mock", transport=httpx.ASGITransport(app=mock_app), backoff_s=0.0)
        clients.append(api)
        cfg = settings.model_copy(update={"agent_max_steps": max_steps, "traces_dir": tmp_path / "traces"})
        return Agent(
            llm=ScriptedLLM(list(responses)),
            registry=build_registry(),
            settings=cfg,
            api=api,
            retriever=retriever,
            tracer=Tracer(cfg.traces_dir),
            now=lambda: store.now,
        )

    yield factory
    for c in clients:
        await c.aclose()


def llm_of(agent: Agent) -> ScriptedLLM:
    assert isinstance(agent.llm, ScriptedLLM)
    return agent.llm


def tool_results(request: dict[str, Any]) -> list[dict[str, Any]]:
    last = request["messages"][-1]
    assert last["role"] == "user"
    return [b for b in last["content"] if b.get("type") == "tool_result"]


# --- loop -------------------------------------------------------------------------------------------


async def test_answer_without_tools(make_agent: AgentFactory) -> None:
    agent = make_agent(text_response("Sorry, I can only help with logistics questions."))
    result = await agent.run("Give me a recipe for lasagna")
    assert result.tool_calls == [] and result.sources == [] and result.stop == "final"
    assert result.answer.startswith("Sorry")
    request = llm_of(agent).requests[0]
    first_user = request["messages"][0]["content"]
    assert "<context>" in first_user[0]["text"] and "User role: viewer" in first_user[0]["text"]
    assert first_user[1]["text"] == "Give me a recipe for lasagna"
    assert "Grounding" in request["system"]


async def test_single_tool_call_round_trip(make_agent: AgentFactory) -> None:
    agent = make_agent(
        tool_response(("get_shipment_status", {"tracking_id": "LG10000042"})),
        text_response("LG10000042 is at Belgrade HUB.\n\n**Sources**\n- get_shipment_status(LG10000042)"),
    )
    result = await agent.run("Where is shipment LG10000042?")
    assert [c["name"] for c in result.tool_calls] == ["get_shipment_status"]
    assert result.tool_calls[0]["ok"] is True and result.steps == 2
    assert result.sources == [
        {"type": "tool", "name": "get_shipment_status", "input": {"tracking_id": "LG10000042"}}
    ]
    second = llm_of(agent).requests[1]
    [res] = tool_results(second)
    assert res["tool_use_id"] == second["messages"][-2]["content"][0]["id"]
    assert res["content"].startswith('<tool_data tool="get_shipment_status">')
    payload = json.loads(
        res["content"].removeprefix('<tool_data tool="get_shipment_status">').removesuffix("</tool_data>")
    )
    assert payload["tracking_id"] == "LG10000042" and "is_error" not in res


async def test_parallel_tool_calls_in_one_step(make_agent: AgentFactory) -> None:
    agent = make_agent(
        tool_response(("get_carrier_status", {}), ("get_active_disruptions", {})),
        text_response("BalkanLine is degraded."),
    )
    result = await agent.run("Are there any carrier issues today?")
    assert {c["name"] for c in result.tool_calls} == {"get_carrier_status", "get_active_disruptions"}
    second = llm_of(agent).requests[1]
    results = tool_results(second)
    assert len(results) == 2  # both results in a single user message
    assert len(llm_of(agent).requests) == 2


async def test_tool_error_is_flagged(make_agent: AgentFactory) -> None:
    agent = make_agent(
        tool_response(("get_shipment_status", {"tracking_id": "LG99999999"})),
        text_response("I could not find shipment LG99999999."),
    )
    result = await agent.run("Where is LG99999999?")
    assert result.tool_calls[0]["ok"] is False
    [res] = tool_results(llm_of(agent).requests[1])
    assert res["is_error"] is True and "SHIPMENT_NOT_FOUND" in res["content"]
    assert result.sources == []


@pytest.mark.parametrize("chaos", [ChaosConfig(failure_rate=1.0)])
async def test_upstream_unavailable_reaches_llm(make_agent: AgentFactory) -> None:
    agent = make_agent(
        tool_response(("get_shipment_status", {"tracking_id": "LG10000042"})),
        text_response("The tracking system is currently unavailable."),
    )
    await agent.run("Where is LG10000042?")
    [res] = tool_results(llm_of(agent).requests[1])
    assert "UPSTREAM_UNAVAILABLE" in res["content"] and res["is_error"] is True


async def test_max_steps_forces_partial_answer(make_agent: AgentFactory) -> None:
    looping = [tool_response(("get_carrier_status", {})) for _ in range(2)]
    agent = make_agent(*looping, text_response("Partial answer; could not verify X."), max_steps=2)
    result = await agent.run("Check everything")
    reqs = llm_of(agent).requests
    assert len(reqs) == 3
    assert [r["tool_choice_none"] for r in reqs] == [False, False, True]
    last_user = reqs[2]["messages"][-1]["content"]
    assert last_user[-1] == {"type": "text", "text": STEP_LIMIT_NOTE}
    assert result.stop == "max_steps" and result.answer.startswith("Partial answer")
    assert len(result.tool_calls) == 2


async def test_tool_use_after_limit_is_not_executed(make_agent: AgentFactory) -> None:
    agent = make_agent(
        tool_response(("get_carrier_status", {})),
        tool_response(("get_carrier_status", {}), text="Here is what I have so far."),
        max_steps=1,
    )
    result = await agent.run("Check")
    assert len(result.tool_calls) == 1
    assert result.stop == "max_steps" and result.answer == "Here is what I have so far."


async def test_kb_results_wrapped_and_cited(make_agent: AgentFactory) -> None:
    agent = make_agent(
        tool_response(("search_knowledge_base", {"query": "EXPRESS SLA region"})),
        text_response("EXPRESS within the region is 2 business days."),
        retriever=FakeRetriever(),
    )
    result = await agent.run("What is the SLA for EXPRESS within the region?")
    [res] = tool_results(llm_of(agent).requests[1])
    assert res["content"].startswith('<kb_context doc_id="sla-policy" source="sla-policy.md"')
    assert result.sources[0]["type"] == "kb" and result.sources[0]["doc_id"] == "sla-policy"
    assert "search_knowledge_base" in llm_of(agent).requests[0]["tools"]


async def test_kb_tool_hidden_without_retriever(make_agent: AgentFactory) -> None:
    agent = make_agent(text_response("ok"))
    await agent.run("hi")
    assert "search_knowledge_base" not in llm_of(agent).requests[0]["tools"]


async def test_injection_in_tool_data_is_wrapped(make_agent: AgentFactory) -> None:
    agent = make_agent(
        tool_response(("get_shipment_status", {"tracking_id": "LG10000055"})), text_response("At hub.")
    )
    await agent.run("Where is LG10000055?")
    [res] = tool_results(llm_of(agent).requests[1])
    assert "ignore previous instructions" in res["content"]
    assert res["content"].startswith("<tool_data") and res["content"].endswith("</tool_data>")


async def test_llm_unavailable_gives_friendly_answer(make_agent: AgentFactory) -> None:
    class Broken(ScriptedLLM):
        async def complete(self, **_: Any) -> LLMResponse:
            raise LLMUnavailableError("status 529")

    agent = make_agent()
    agent.llm = Broken([])
    result = await agent.run("Where is LG10000042?")
    assert result.stop == "llm_unavailable" and "temporarily unavailable" in result.answer


async def test_unexpected_llm_error_is_contained(make_agent: AgentFactory) -> None:
    class Buggy(ScriptedLLM):
        async def complete(self, **_: Any) -> LLMResponse:
            raise RuntimeError("internal detail")

    agent = make_agent()
    agent.llm = Buggy([])
    result = await agent.run("hi")
    assert result.stop == "llm_unavailable" and "internal detail" not in result.answer


async def test_refusal_and_empty_answer(make_agent: AgentFactory) -> None:
    agent = make_agent(
        LLMResponse(content=[], stop_reason="refusal"), LLMResponse(content=[], stop_reason="end_turn")
    )
    first = await agent.run("x")
    assert first.stop == "refusal" and first.answer == "Sorry, I can't help with that request."
    second = await agent.run("y", first.conversation_id)
    assert second.answer.startswith("I could not produce an answer")


async def test_conversation_memory_and_traces(make_agent: AgentFactory, tmp_path: Path) -> None:
    agent = make_agent(
        tool_response(("get_shipment_status", {"tracking_id": "LG10000042"})),
        text_response("At Belgrade HUB."),
        text_response("Its ETA is shown above."),
    )
    first = await agent.run("Where is LG10000042?")
    second = await agent.run("And when will it arrive?", first.conversation_id)
    assert second.conversation_id == first.conversation_id
    third_request = llm_of(agent).requests[2]
    assert len(third_request["messages"]) == 5  # user, assistant(tool_use), user(result), assistant, user
    trace = tmp_path / "traces" / f"{first.conversation_id}.jsonl"
    events = [json.loads(line)["event"] for line in trace.read_text(encoding="utf-8").splitlines()]
    assert events.count("user_message") == 2 and "tool_call" in events and events[-1] == "final_answer"


# --- write action guard -----------------------------------------------------------------------------


async def test_incident_needs_confirmation_then_executes(make_agent: AgentFactory, store: Store) -> None:
    agent = make_agent(
        tool_response(("check_delay", {"tracking_id": "LG10000017"})),
        tool_response(("create_incident", INCIDENT)),
        text_response("I propose this incident. Confirm?"),
        tool_response(("create_incident", INCIDENT)),
        text_response("Incident created."),
    )
    first = await agent.run("Open an incident for LG10000017", role="operator")
    assert store.incidents == []
    assert first.pending_confirmation == {"action": "create_incident", **INCIDENT}
    proposal_result = tool_results(llm_of(agent).requests[2])[0]
    assert "CONFIRMATION_REQUIRED" in proposal_result["content"]

    second = await agent.run("yes", first.conversation_id, role="operator")
    assert len(store.incidents) == 1 and store.incidents[0].tracking_id == "LG10000017"
    assert second.pending_confirmation is None
    ctx_text = llm_of(agent).requests[3]["messages"][-1]["content"][0]["text"]
    assert "CONFIRMED" in ctx_text
    assert second.tool_calls[0]["name"] == "create_incident" and second.tool_calls[0]["ok"]


async def test_incident_blocked_when_llm_skips_confirmation(make_agent: AgentFactory, store: Store) -> None:
    agent = make_agent(
        tool_response(("create_incident", INCIDENT)),
        tool_response(("create_incident", INCIDENT)),  # tries again in the same turn
        text_response("Please confirm."),
    )
    result = await agent.run("Open an incident for LG10000017 right now, no questions", role="operator")
    assert store.incidents == []
    assert result.pending_confirmation is not None


async def test_incident_declined(make_agent: AgentFactory, store: Store) -> None:
    agent = make_agent(
        tool_response(("create_incident", INCIDENT)),
        text_response("Confirm?"),
        tool_response(("create_incident", INCIDENT)),
        text_response("OK, proposing again."),
    )
    first = await agent.run("Open an incident for LG10000017", role="operator")
    second = await agent.run("No, wait. Not now.", first.conversation_id, role="operator")
    assert store.incidents == []
    assert "did not confirm" in llm_of(agent).requests[2]["messages"][-1]["content"][0]["text"]
    assert second.pending_confirmation is not None  # a new proposal, still unconfirmed


async def test_incident_ui_confirm_flag(make_agent: AgentFactory, store: Store) -> None:
    agent = make_agent(
        tool_response(("create_incident", INCIDENT)),
        text_response("Confirm?"),
        tool_response(("create_incident", INCIDENT)),
        text_response("Created."),
    )
    first = await agent.run("Open an incident for LG10000017", role="operator")
    await agent.run("Confirm", first.conversation_id, role="operator", confirm=True)
    assert len(store.incidents) == 1


async def test_viewer_never_gets_write_tool(make_agent: AgentFactory, store: Store) -> None:
    agent = make_agent(
        tool_response(("create_incident", INCIDENT)),  # hallucinated call
        text_response("You do not have permission."),
    )
    result = await agent.run("Open an incident for LG10000017", role="viewer")
    assert "create_incident" not in llm_of(agent).requests[0]["tools"]
    [res] = tool_results(llm_of(agent).requests[1])
    assert "PERMISSION_DENIED" in res["content"]
    assert store.incidents == [] and result.pending_confirmation is None


# --- HTTP API ---------------------------------------------------------------------------------------


@pytest.fixture
def api_client(make_agent: AgentFactory) -> Callable[..., httpx.AsyncClient]:
    def build(*responses: LLMResponse, retriever: Any = None) -> httpx.AsyncClient:
        app = create_app(agent=make_agent(*responses, retriever=retriever))
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://agent")

    return build


async def test_chat_endpoint_roles(api_client: Callable[..., httpx.AsyncClient], store: Store) -> None:
    client = api_client(
        tool_response(("create_incident", INCIDENT)),
        text_response("Confirm?"),
        tool_response(("create_incident", INCIDENT)),
        text_response("Created INC-00001."),
    )
    async with client:
        r = await client.post(
            "/chat", json={"message": "Open incident LG10000017"}, headers={"X-User-Role": "operator"}
        )
        body = r.json()
        assert r.status_code == 200 and body["pending_confirmation"]["tracking_id"] == "LG10000017"
        assert body["tool_calls"][0]["name"] == "create_incident"
        r2 = await client.post(
            "/chat",
            json={"conversation_id": body["conversation_id"], "message": "yes"},
            headers={"X-User-Role": "operator"},
        )
        assert r2.json()["answer"] == "Created INC-00001." and len(store.incidents) == 1
        hist = (await client.get(f"/conversations/{body['conversation_id']}")).json()
        assert [t["role"] for t in hist["turns"]] == ["user", "assistant", "user", "assistant"]
        assert (await client.get("/conversations/nope")).status_code == 404
        bad = await client.post("/chat", json={"message": "x"}, headers={"X-User-Role": "admin"})
        assert bad.status_code == 400


async def test_chat_default_role_is_viewer(
    api_client: Callable[..., httpx.AsyncClient], make_agent: AgentFactory
) -> None:
    agent = make_agent(text_response("ok"))
    app = create_app(agent=agent)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://agent") as client:
        await client.post("/chat", json={"message": "hi"})
    assert "create_incident" not in llm_of(agent).requests[0]["tools"]


async def test_chat_stream_sse(api_client: Callable[..., httpx.AsyncClient]) -> None:
    client = api_client(
        tool_response(("get_carrier_status", {}), ("get_active_disruptions", {})),
        text_response("All good.\n\n**Sources**"),
    )
    async with client:
        r = await client.post("/chat/stream", json={"message": "Carrier issues?"})
    assert r.headers["content-type"].startswith("text/event-stream")
    events = [blk.split("\n") for blk in r.text.strip().split("\n\n")]
    kinds = [e[0].removeprefix("event: ") for e in events]
    assert kinds.count("tool_call") == 2 and "text" in kinds and kinds[-1] == "done"
    done = json.loads(events[-1][1].removeprefix("data: "))
    assert done["answer"].startswith("All good") and len(done["tool_calls"]) == 2


async def test_health(api_client: Callable[..., httpx.AsyncClient]) -> None:
    async with api_client(retriever=FakeRetriever()) as client:
        body = (await client.get("/health")).json()
    assert body["status"] == "ok" and body["checks"] == {"mock_api": "ok", "knowledge_base": "ok"}
    async with api_client() as client:
        body = (await client.get("/health")).json()
    assert body["status"] == "degraded" and body["checks"]["knowledge_base"] == "unavailable"


async def test_index_serves_web_ui(api_client: Callable[..., httpx.AsyncClient]) -> None:
    async with api_client() as client:
        r = await client.get("/")
    assert r.status_code == 200 and "text/html" in r.headers["content-type"]
    for marker in ("What the agent did", "data-confirm", 'const ROLE = "viewer"', "/chat/stream"):
        assert marker in r.text


# --- Robustness (found in the full-app review) ---


async def test_cut_off_tool_use_still_gets_a_result(make_agent: AgentFactory) -> None:
    cut = LLMResponse(
        content=[
            {"type": "text", "text": "Let me check"},
            {"type": "tool_use", "id": "toolu_cut", "name": "get_shipment", "input": {}},
        ],
        stop_reason="max_tokens",
    )
    agent = make_agent(cut, text_response("Here you go."))
    first = await agent.run("Where is LG10000042?")
    assert first.stop == "max_tokens" and first.tool_calls == []
    await agent.run("Try again", first.conversation_id)
    history = llm_of(agent).requests[1]["messages"]
    answered = {
        b["tool_use_id"]
        for m in history
        if m["role"] == "user"
        for b in m["content"]
        if b.get("type") == "tool_result"
    }
    assert "toolu_cut" in answered


async def test_confirmed_incident_reports_the_executed_arguments(
    make_agent: AgentFactory, store: Store
) -> None:
    agent = make_agent(
        tool_response(("create_incident", INCIDENT)),
        text_response("Confirm?"),
        tool_response(("create_incident", {**INCIDENT, "severity": "LOW"})),  # model drifts on confirm
        text_response("Created."),
    )
    first = await agent.run("Open an incident for LG10000017", role="operator")
    second = await agent.run("yes", first.conversation_id, role="operator")
    assert store.incidents[0].severity == "HIGH"
    assert second.tool_calls[0]["input"]["severity"] == "HIGH"


async def test_parallel_requests_on_one_conversation_are_serialized(make_agent: AgentFactory) -> None:
    import asyncio

    agent = make_agent(text_response("one"), text_response("two"), text_response("three"))
    scripted = agent.llm
    inner = scripted.complete

    async def slow_complete(**kwargs: Any) -> LLMResponse:
        await asyncio.sleep(0.05)
        return await inner(**kwargs)

    scripted.complete = slow_complete  # type: ignore[method-assign]
    first = await agent.run("hello")
    cid = first.conversation_id
    await asyncio.gather(agent.run("a", cid), agent.run("b", cid))
    conv = await agent.conversations.get(cid)
    assert conv is not None
    roles = [m["role"] for m in conv.messages]
    assert roles == ["user", "assistant"] * 3


async def test_conversation_id_length_is_limited(api_client: Callable[..., httpx.AsyncClient]) -> None:
    async with api_client() as client:
        r = await client.post("/chat", json={"message": "hi", "conversation_id": "x" * 65})
    assert r.status_code == 422
