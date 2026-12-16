"""Agent service (port 8000): /chat, /chat/stream, /conversations/{id}, /health, and the web UI."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from agent.config import get_settings
from agent.loop import Agent, AgentResult
from agent.observability import configure_logging
from agent.tools.registry import ROLES, Role

WEB_INDEX = Path(__file__).resolve().parent.parent / "web" / "index.html"


class ChatRequest(BaseModel):
    conversation_id: str | None = None
    message: str = Field(min_length=1, max_length=4000)
    confirm: bool | None = Field(
        default=None, description="Set by the UI Confirm/Cancel buttons to answer a pending confirmation."
    )


class ToolCallOut(BaseModel):
    name: str
    input: dict[str, Any]
    duration_ms: int
    ok: bool


class ChatResponse(BaseModel):
    conversation_id: str
    answer: str
    sources: list[dict[str, Any]]
    tool_calls: list[ToolCallOut]
    pending_confirmation: dict[str, Any] | None = None


def to_response(result: AgentResult) -> ChatResponse:
    return ChatResponse(
        conversation_id=result.conversation_id,
        answer=result.answer,
        sources=result.sources,
        tool_calls=[ToolCallOut(**tc) for tc in result.tool_calls],
        pending_confirmation=result.pending_confirmation,
    )


def parse_role(value: str | None) -> Role:
    role = (value or "viewer").strip().lower()
    if role not in ROLES:
        raise HTTPException(status_code=400, detail=f"Unknown role '{value}'. Use 'viewer' or 'operator'.")
    return "operator" if role == "operator" else "viewer"


def create_app(agent: Agent | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if app.state.agent is None:
            from agent.service import build_agent

            settings = get_settings()
            configure_logging(settings.log_level)
            app.state.agent = build_agent(settings)
        yield
        await app.state.agent.api.aclose()

    app = FastAPI(title="Logix Freight - Logistics Operations Agent", version="1.0.0", lifespan=lifespan)
    app.state.agent = agent

    def get_agent(request: Request) -> Agent:
        current: Agent = request.app.state.agent
        return current

    @app.post("/chat", response_model=ChatResponse)
    async def chat(
        body: ChatRequest, request: Request, x_user_role: str | None = Header(default=None)
    ) -> ChatResponse:
        role = parse_role(x_user_role)
        result = await get_agent(request).run(
            body.message, body.conversation_id, role=role, confirm=body.confirm
        )
        return to_response(result)

    @app.post("/chat/stream")
    async def chat_stream(
        body: ChatRequest, request: Request, x_user_role: str | None = Header(default=None)
    ) -> StreamingResponse:
        role = parse_role(x_user_role)
        agent_ = get_agent(request)
        queue: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()

        async def on_event(kind: str, data: dict[str, Any]) -> None:
            await queue.put((kind, data))

        async def run() -> None:
            try:
                result = await agent_.run(
                    body.message, body.conversation_id, role=role, confirm=body.confirm, on_event=on_event
                )
                await queue.put(("done", to_response(result).model_dump()))
            except Exception:
                await queue.put(
                    ("error", {"message": "Something went wrong while answering. Please try again."})
                )
            finally:
                await queue.put(None)

        async def events() -> AsyncIterator[str]:
            task = asyncio.create_task(run())
            try:
                while (item := await queue.get()) is not None:
                    kind, data = item
                    yield f"event: {kind}\ndata: {json.dumps(data, default=str)}\n\n"
            finally:
                await task

        return StreamingResponse(events(), media_type="text/event-stream")

    @app.get("/conversations/{conversation_id}")
    async def conversation(conversation_id: str, request: Request) -> dict[str, Any]:
        conv = get_agent(request).conversations.get(conversation_id)
        if conv is None:
            raise HTTPException(status_code=404, detail="Conversation not found")
        return {
            "conversation_id": conv.conversation_id,
            "pending_confirmation": conv.pending_confirmation.public() if conv.pending_confirmation else None,
            "turns": [
                {
                    "role": t.role,
                    "text": t.text,
                    "at": t.at.isoformat(),
                    "tool_calls": t.tool_calls,
                    "sources": t.sources,
                }
                for t in conv.turns
            ],
        }

    @app.get("/health")
    async def health(request: Request) -> dict[str, Any]:
        agent_ = get_agent(request)
        api = await agent_.api.get("/health")
        kb_chunks = None
        if agent_.retriever is not None:
            count = getattr(agent_.retriever, "count", None)
            kb_chunks = count() if callable(count) else None
        checks = {
            "mock_api": "ok" if api.ok else "unavailable",
            "knowledge_base": "ok" if kb_chunks else "unavailable",
        }
        return {
            "status": "ok" if all(v == "ok" for v in checks.values()) else "degraded",
            "checks": checks,
            "kb_chunks": kb_chunks,
        }

    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        if not WEB_INDEX.exists():
            raise HTTPException(status_code=404, detail="web/index.html not found")
        return FileResponse(WEB_INDEX)

    return app


app = create_app()
