"""Tool registry: JSON schemas for the LLM, input validation, dispatch, write-action guard."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

import structlog
from pydantic import BaseModel, ValidationError

from agent.clients.mock_api import MockApiClient
from agent.config import Settings
from agent.memory import Conversation, PendingConfirmation

log = structlog.get_logger(__name__)

Role = Literal["viewer", "operator"]
ROLES: tuple[Role, ...] = ("viewer", "operator")


class KnowledgeRetriever(Protocol):
    def search(self, query: str, top_k: int | None = None, category: str | None = None) -> dict[str, Any]: ...


def _utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass
class ToolContext:
    api: MockApiClient
    settings: Settings
    role: Role = "viewer"
    conversation: Conversation | None = None
    retriever: KnowledgeRetriever | None = None
    now: Callable[[], datetime] = _utcnow

    @property
    def tz(self) -> str:
        return self.settings.app_timezone


Handler = Callable[[Any, ToolContext], Awaitable[dict[str, Any]]]


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    input_model: type[BaseModel]
    handler: Handler
    write: bool = False

    def definition(self) -> dict[str, Any]:
        schema = self.input_model.model_json_schema()
        schema.pop("title", None)
        for prop in schema.get("properties", {}).values():
            prop.pop("title", None)
        return {"name": self.name, "description": self.description, "input_schema": schema}


@dataclass
class ToolOutcome:
    name: str
    input: dict[str, Any]
    output: dict[str, Any]
    duration_ms: int
    tool_use_id: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return "error" not in self.output


class ToolRegistry:
    def __init__(self, tools: Sequence[Tool]) -> None:
        self._tools = {t.name: t for t in tools}

    def names(self) -> list[str]:
        return list(self._tools)

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def definitions(self, role: Role, *, has_retriever: bool = True) -> list[dict[str, Any]]:
        """Tool definitions offered to the LLM. Viewers never see write tools."""
        return [
            t.definition()
            for t in self._tools.values()
            if (role == "operator" or not t.write) and (has_retriever or t.name != "search_knowledge_base")
        ]

    async def execute(
        self, name: str, raw_input: dict[str, Any], ctx: ToolContext, tool_use_id: str | None = None
    ) -> ToolOutcome:
        started = time.perf_counter()
        output, executed_input = await self._dispatch(name, raw_input, ctx)
        duration = int((time.perf_counter() - started) * 1000)
        outcome = ToolOutcome(
            name=name, input=executed_input, output=output, duration_ms=duration, tool_use_id=tool_use_id
        )
        log.info("tool_call", tool_name=name, latency_ms=duration, ok=outcome.ok)
        return outcome

    async def execute_many(
        self, calls: Sequence[tuple[str, dict[str, Any], str | None]], ctx: ToolContext
    ) -> list[ToolOutcome]:
        """Run several tool calls of one LLM step concurrently."""
        return list(await asyncio.gather(*(self.execute(n, i, ctx, tid) for n, i, tid in calls)))

    async def _dispatch(
        self, name: str, raw_input: dict[str, Any], ctx: ToolContext
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Run one tool call. Returns the output and the input that was actually used."""
        tool = self._tools.get(name)
        if tool is None:
            return {"error": "UNKNOWN_TOOL", "message": f"No tool named {name}."}, raw_input
        try:
            args = tool.input_model.model_validate(raw_input)
        except ValidationError as exc:
            first = exc.errors()[0]
            where = ".".join(str(p) for p in first["loc"])
            return {"error": "INVALID_INPUT", "message": f"{where}: {first['msg']}"}, raw_input
        used_input = raw_input
        if tool.write:
            guarded = self._guard_write(tool, args, ctx)
            if guarded is not None:
                return guarded, raw_input
            assert ctx.conversation is not None and ctx.conversation.pending_confirmation is not None
            # Execute exactly what the user saw and confirmed, then consume the confirmation.
            pending = ctx.conversation.pending_confirmation
            used_input = {"tracking_id": pending.tracking_id, **pending.arguments}
            args = tool.input_model.model_validate(used_input)
            ctx.conversation.pending_confirmation = None
        try:
            return await tool.handler(args, ctx), used_input
        except Exception as exc:  # never leak internals to the LLM
            log.exception("tool_failed", tool_name=name, error=str(exc))
            return {"error": "INTERNAL_ERROR", "message": "The tool failed unexpectedly."}, used_input

    @staticmethod
    def _guard_write(tool: Tool, args: BaseModel, ctx: ToolContext) -> dict[str, Any] | None:
        """Return a result that replaces execution, or None if the write may run."""
        if ctx.role != "operator":
            return {
                "error": "PERMISSION_DENIED",
                "message": f"The '{ctx.role}' role cannot run {tool.name}. Only operators can.",
            }
        data = args.model_dump()
        tracking_id = str(data.get("tracking_id", ""))
        conv = ctx.conversation
        if conv is None:
            return {
                "error": "CONFIRMATION_REQUIRED",
                "message": "Write actions need a conversation to confirm in.",
            }
        pending = conv.pending_confirmation
        if (
            pending is not None
            and pending.confirmed
            and pending.tool == tool.name
            and pending.tracking_id == tracking_id
        ):
            return None
        arguments = {k: v for k, v in data.items() if k != "tracking_id"}
        conv.pending_confirmation = PendingConfirmation(
            tool=tool.name, tracking_id=tracking_id, arguments=arguments
        )
        return {
            "status": "CONFIRMATION_REQUIRED",
            "executed": False,
            "proposal": {"tracking_id": tracking_id, **arguments},
            "message": (
                "Not executed yet. Show this proposal (reason, severity, summary) to the user and ask "
                "them to confirm. Call this tool again only after the user explicitly confirms "
                "in their next message."
            ),
        }
