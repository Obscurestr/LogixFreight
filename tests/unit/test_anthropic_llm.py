"""AnthropicLLM against the real SDK with the HTTP layer mocked (SSE stream), so no API key is needed."""

from __future__ import annotations

import json
from typing import Any

import httpx2
import pytest

from agent.llm import AnthropicLLM, LLMUnavailableError


class Recorder:
    """httpx2 mock transport: records requests and replays one canned response. No network."""

    def __init__(self, status: int = 200, text: str = "", body: Any = None) -> None:
        self.requests: list[httpx2.Request] = []
        self.status, self.text, self.body = status, text, body

    def handler(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        if self.body is not None:
            return httpx2.Response(self.status, json=self.body)
        return httpx2.Response(self.status, text=self.text, headers={"content-type": "text/event-stream"})

    def llm(self, **kwargs: Any) -> AnthropicLLM:
        client = httpx2.AsyncClient(transport=httpx2.MockTransport(self.handler))
        return AnthropicLLM(api_key="test-key", http_client=client, max_retries=0, **kwargs)


def sse(*events: dict[str, Any]) -> str:
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)


STREAM = sse(
    {
        "type": "message_start",
        "message": {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": "claude-sonnet-5-5",
            "content": [],
            "stop_reason": None,
            "stop_sequence": None,
            "usage": {
                "input_tokens": 120,
                "output_tokens": 1,
                "cache_read_input_tokens": 100,
                "cache_creation_input_tokens": 7,
            },
        },
    },
    {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
    {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Checking "}},
    {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "now."}},
    {"type": "content_block_stop", "index": 0},
    {
        "type": "content_block_start",
        "index": 1,
        "content_block": {"type": "tool_use", "id": "toolu_1", "name": "get_shipment_status", "input": {}},
    },
    {
        "type": "content_block_delta",
        "index": 1,
        "delta": {"type": "input_json_delta", "partial_json": '{"tracking_id": "LG10000042"}'},
    },
    {"type": "content_block_stop", "index": 1},
    {
        "type": "message_delta",
        "delta": {"stop_reason": "tool_use", "stop_sequence": None},
        "usage": {"output_tokens": 30},
    },
    {"type": "message_stop"},
)


async def test_stream_request_and_parsing() -> None:
    rec = Recorder(text=STREAM)
    llm = rec.llm(model="claude-sonnet-5-5", effort="medium")
    deltas: list[str] = []

    async def on_text(t: str) -> None:
        deltas.append(t)

    tools = [{"name": "get_shipment_status", "description": "d", "input_schema": {"type": "object"}}]
    resp = await llm.complete(
        system="sys", messages=[{"role": "user", "content": "hi"}], tools=tools, on_text=on_text
    )
    assert deltas == ["Checking ", "now."]
    assert resp.stop_reason == "tool_use" and resp.input_tokens == 120 and resp.output_tokens == 30
    assert resp.cache_read_tokens == 100 and resp.cache_write_tokens == 7
    assert resp.content[0] == {"type": "text", "text": "Checking now."}
    assert resp.content[1]["type"] == "tool_use" and resp.content[1]["input"] == {"tracking_id": "LG10000042"}

    request = rec.requests[-1]
    assert str(request.url).startswith("https://api.anthropic.com/v1/messages")
    body = json.loads(request.content)
    assert body["model"] == "claude-sonnet-5-5" and body["stream"] is True
    assert body["output_config"] == {"effort": "medium"}
    assert body["cache_control"] == {"type": "ephemeral"}
    assert body["fallbacks"] == "default"
    assert body["tools"][0]["eager_input_streaming"] is True
    assert "tool_choice" not in body and "thinking" not in body
    assert "server-side-fallback-2026-07-01" in request.headers["anthropic-beta"]


async def test_tool_choice_none_and_no_fallback() -> None:
    rec = Recorder(text=STREAM)
    llm = rec.llm(model="m", effort="", refusal_fallback=False)
    await llm.complete(
        system="s",
        messages=[{"role": "user", "content": "hi"}],
        tools=[{"name": "t", "description": "d", "input_schema": {"type": "object"}}],
        tool_choice_none=True,
    )
    body = json.loads(rec.requests[-1].content)
    assert body["tool_choice"] == {"type": "none"}
    assert "fallbacks" not in body and "output_config" not in body


@pytest.mark.parametrize("status", [401, 429, 500])
async def test_api_errors_become_llm_unavailable(status: int) -> None:
    rec = Recorder(status=status, body={"type": "error", "error": {"type": "x", "message": "m"}})
    llm = rec.llm(model="m")
    with pytest.raises(LLMUnavailableError):
        await llm.complete(system="s", messages=[{"role": "user", "content": "hi"}], tools=[])
    assert len(rec.requests) == 1


async def test_connection_error_becomes_llm_unavailable() -> None:
    def fail(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("down", request=request)

    llm = AnthropicLLM(
        model="m", api_key="k", http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(fail))
    )
    with pytest.raises(LLMUnavailableError):
        await llm.complete(system="s", messages=[{"role": "user", "content": "hi"}], tools=[])


async def test_missing_credentials_become_llm_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("ANTHROPIC_CONFIG_DIR", "/nonexistent-dir")
    rec = Recorder(text=STREAM)
    llm = AnthropicLLM(model="m", http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(rec.handler)))
    with pytest.raises(LLMUnavailableError, match="credentials"):
        await llm.complete(system="s", messages=[{"role": "user", "content": "hi"}], tools=[])
    assert rec.requests == []
