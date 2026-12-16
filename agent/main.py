"""Agent service (port 8000): /chat, /chat/stream, /conversations/{id}, /health, and the web UI."""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from agent.config import get_settings
from agent.loop import Agent, AgentResult
from agent.memory import ConversationStoreError
from agent.observability import configure_logging
from agent.tools.registry import ROLES, Role

WEB_INDEX = Path(__file__).resolve().parent.parent / "web" / "index.html"


class ChatRequest(BaseModel):
    conversation_id: str | None = Field(default=None, max_length=64)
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


AUTH_EXEMPT_PATHS = frozenset({"/health"})


def password_matches(authorization: str | None, password: str) -> bool:
    """HTTP Basic check: any user name, the configured password (constant-time comparison)."""
    scheme, _, encoded = (authorization or "").partition(" ")
    if scheme.lower() != "basic" or not encoded:
        return False
    try:
        decoded = base64.b64decode(encoded.strip(), validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError):
        return False
    _, sep, given = decoded.partition(":")
    return bool(sep) and secrets.compare_digest(given.encode("utf-8"), password.encode("utf-8"))


def create_app(agent: Agent | None = None, app_password: str | None = None) -> FastAPI:
    build_lock = asyncio.Lock()

    async def ensure_agent(app: FastAPI) -> Agent:
        # Built lazily as well as at startup: serverless runtimes may skip the ASGI lifespan.
        if app.state.agent is None:
            async with build_lock:
                if app.state.agent is None:
                    from agent.service import build_agent

                    settings = get_settings()
                    configure_logging(settings.log_level)
                    app.state.agent = build_agent(settings)
        current: Agent = app.state.agent
        return current

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        await ensure_agent(app)
        yield
        await app.state.agent.aclose()

    app = FastAPI(title="Logix Freight - Logistics Operations Agent", version="1.0.0", lifespan=lifespan)
    app.state.agent = agent

    if app_password:
        password = app_password

        @app.middleware("http")
        async def require_password(request: Request, call_next: Any) -> Response:
            if request.url.path in AUTH_EXEMPT_PATHS or password_matches(
                request.headers.get("authorization"), password
            ):
                response: Response = await call_next(request)
                return response
            return JSONResponse(
                status_code=401,
                content={"detail": "Authentication required"},
                headers={"WWW-Authenticate": 'Basic realm="Logix agent", charset="UTF-8"'},
            )

    @app.exception_handler(ConversationStoreError)
    async def _store_unavailable(_: Request, exc: ConversationStoreError) -> JSONResponse:
        return JSONResponse(
            status_code=503,
            content={"detail": "Conversation storage is temporarily unavailable. Please try again."},
        )

    async def get_agent(request: Request) -> Agent:
        return await ensure_agent(request.app)

    @app.post("/chat", response_model=ChatResponse)
    async def chat(
        body: ChatRequest, request: Request, x_user_role: str | None = Header(default=None)
    ) -> ChatResponse:
        role = parse_role(x_user_role)
        result = await (await get_agent(request)).run(
            body.message, body.conversation_id, role=role, confirm=body.confirm
        )
        return to_response(result)

    @app.post("/chat/stream")
    async def chat_stream(
        body: ChatRequest, request: Request, x_user_role: str | None = Header(default=None)
    ) -> StreamingResponse:
        role = parse_role(x_user_role)
        agent_ = await get_agent(request)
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
        conv = await (await get_agent(request)).conversations.get(conversation_id)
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
        agent_ = await get_agent(request)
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
            "conversation_store": agent_.conversations.backend,
        }

    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        if not WEB_INDEX.exists():
            raise HTTPException(status_code=404, detail="web/index.html not found")
        return FileResponse(WEB_INDEX)

    return app


app = create_app(app_password=get_settings().app_password)
