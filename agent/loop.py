"""Hand-written agent loop: message -> LLM -> tool_use -> execute (in parallel) -> tool_result -> ..."""

from __future__ import annotations

import asyncio
import json
import weakref
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import structlog

from agent.clients.mock_api import MockApiClient
from agent.config import Settings
from agent.formatting import fmt_dt
from agent.llm import LLMClient, LLMResponse, LLMUnavailableError
from agent.memory import (
    Conversation,
    ConversationStore,
    ConversationStoreError,
    InMemoryConversationStore,
    Turn,
)
from agent.observability import Tracer
from agent.tools.registry import KnowledgeRetriever, Role, ToolContext, ToolOutcome, ToolRegistry

log = structlog.get_logger(__name__)

SYSTEM_PROMPT_PATH = Path(__file__).parent / "prompts" / "system.md"
EventCallback = Callable[[str, dict[str, Any]], Awaitable[None]]

STEP_LIMIT_NOTE = (
    "Step limit reached: do not call any more tools. Answer now with what the tool results above "
    "show, and state clearly which parts of the question you could not verify."
)
LLM_UNAVAILABLE_ANSWER = (
    "Sorry - the assistant is temporarily unavailable, so I could not answer your question. "
    "Please try again in a moment."
)
REFUSAL_ANSWER = "Sorry, I can't help with that request."
TOOL_NOT_RUN = "Not executed: the response ended before this tool could run."


def load_system_prompt() -> str:
    return SYSTEM_PROMPT_PATH.read_text(encoding="utf-8").strip()


@dataclass
class AgentResult:
    conversation_id: str
    answer: str
    sources: list[dict[str, Any]]
    tool_calls: list[dict[str, Any]]
    pending_confirmation: dict[str, Any] | None
    steps: int
    stop: str  # "final" | "max_steps" | "llm_unavailable" | "refusal" | "max_tokens"
    usage: dict[str, int] = field(default_factory=dict)


def wrap_tool_result(outcome: ToolOutcome) -> str:
    """Wrap untrusted tool output so the system prompt can tell the model to treat it as data."""
    if outcome.name == "search_knowledge_base" and outcome.ok:
        parts = []
        for r in outcome.output.get("results", []):
            parts.append(
                f'<kb_context doc_id="{r["doc_id"]}" source="{r["source"]}" section="{r["section"]}">\n'
                f"{r['text']}\n</kb_context>"
            )
        if not parts:
            note = outcome.output.get("note", "NO_RELEVANT_DOCUMENTS")
            payload = json.dumps({"results": [], "note": note})
            return f'<tool_data tool="search_knowledge_base">{payload}</tool_data>'
        return "\n".join(parts)
    body = json.dumps(outcome.output, ensure_ascii=False, separators=(",", ":"))
    return f'<tool_data tool="{outcome.name}">{body}</tool_data>'


def collect_sources(outcomes: list[ToolOutcome]) -> list[dict[str, Any]]:
    sources: list[dict[str, Any]] = []
    seen: set[str] = set()
    for o in outcomes:
        if not o.ok:
            continue
        if o.name == "search_knowledge_base":
            for r in o.output.get("results", []):
                key = f"kb:{r['doc_id']}:{r['section']}"
                if key not in seen:
                    seen.add(key)
                    sources.append(
                        {
                            "type": "kb",
                            "doc_id": r["doc_id"],
                            "title": r["title"],
                            "section": r["section"],
                            "source": r["source"],
                        }
                    )
        else:
            key = f"tool:{o.name}:{json.dumps(o.input, sort_keys=True)}"
            if key not in seen:
                seen.add(key)
                sources.append({"type": "tool", "name": o.name, "input": o.input})
    return sources


def _text_of(response: LLMResponse) -> str:
    return "\n\n".join(
        b["text"] for b in response.content if b.get("type") == "text" and b.get("text")
    ).strip()


class Agent:
    def __init__(
        self,
        llm: LLMClient,
        registry: ToolRegistry,
        settings: Settings,
        api: MockApiClient,
        retriever: KnowledgeRetriever | None = None,
        conversations: ConversationStore | None = None,
        tracer: Tracer | None = None,
        system_prompt: str | None = None,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.llm = llm
        self.registry = registry
        self.settings = settings
        self.api = api
        self.retriever = retriever
        self.conversations: ConversationStore = conversations or InMemoryConversationStore()
        self.tracer = tracer or Tracer(None)
        self.system_prompt = system_prompt or load_system_prompt()
        self.now = now or (lambda: datetime.now(UTC))
        # One run at a time per conversation, so parallel requests cannot interleave its history.
        self._locks: weakref.WeakValueDictionary[str, asyncio.Lock] = weakref.WeakValueDictionary()

    def _lock_for(self, conversation_id: str | None) -> asyncio.Lock:
        if not conversation_id:
            return asyncio.Lock()  # a new conversation cannot be shared yet
        lock = self._locks.get(conversation_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[conversation_id] = lock
        return lock

    async def aclose(self) -> None:
        await self.api.aclose()
        close = getattr(self.conversations, "aclose", None)
        if close is not None:
            await close()

    def _context_block(self, role: Role, confirmation: str | None, conv: Conversation) -> str:
        lines = [
            f"Current time: {fmt_dt(self.now(), self.settings.app_timezone)} ({self.settings.app_timezone})",
            f"User role: {role}" + (" (read-only: cannot create incidents)" if role == "viewer" else ""),
        ]
        pending = conv.pending_confirmation
        if confirmation == "confirmed" and pending is not None:
            lines.append(
                f"The user CONFIRMED the pending {pending.tool} proposal for {pending.tracking_id}. "
                f"Call {pending.tool} now with the same arguments."
            )
        elif confirmation == "declined":
            lines.append(
                "The user did not confirm the pending incident proposal; it was discarded. Do not create it."
            )
        return "<context>\n" + "\n".join(lines) + "\n</context>"

    async def run(
        self,
        message: str,
        conversation_id: str | None = None,
        role: Role = "viewer",
        confirm: bool | None = None,
        on_event: EventCallback | None = None,
    ) -> AgentResult:
        lock = self._lock_for(conversation_id)
        async with lock:
            conv = await self.conversations.get_or_create(conversation_id)  # may raise ConversationStoreError
            cid = conv.conversation_id
            structlog.contextvars.bind_contextvars(conversation_id=cid)
            try:
                result = await self._run(conv, message, role, confirm, on_event)
                try:
                    await self.conversations.save(conv)
                except ConversationStoreError as exc:
                    # The answer is still valid; only follow-up context (and any pending proposal) is lost.
                    log.error("conversation_save_failed", error=str(exc))
                return result
            finally:
                structlog.contextvars.unbind_contextvars("conversation_id")

    async def _run(
        self,
        conv: Conversation,
        message: str,
        role: Role,
        confirm: bool | None,
        on_event: EventCallback | None,
    ) -> AgentResult:
        cid = conv.conversation_id
        confirmation = conv.begin_user_turn(message, confirm)
        self.tracer.record(cid, "user_message", role=role, message=message, confirmation=confirmation)
        conv.messages.append(
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": self._context_block(role, confirmation, conv)},
                    {"type": "text", "text": message},
                ],
            }
        )

        async def emit(kind: str, data: dict[str, Any]) -> None:
            if on_event is not None:
                await on_event(kind, data)

        async def on_text(delta: str) -> None:
            await emit("text", {"delta": delta})

        ctx = ToolContext(
            api=self.api,
            settings=self.settings,
            role=role,
            conversation=conv,
            retriever=self.retriever,
            now=self.now,
        )
        tools = self.registry.definitions(role, has_retriever=self.retriever is not None)
        outcomes: list[ToolOutcome] = []
        usage = {"input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 0, "cache_write_tokens": 0}
        max_steps = max(1, self.settings.agent_max_steps)
        answer = ""
        stop = "final"
        step = 0

        while True:
            step += 1
            limit_reached = step > max_steps
            try:
                response = await self.llm.complete(
                    system=self.system_prompt,
                    messages=conv.messages,
                    tools=tools,
                    tool_choice_none=limit_reached,
                    on_text=on_text,
                )
            except LLMUnavailableError as exc:
                log.error("llm_unavailable", step=step, error=str(exc))
                self.tracer.record(cid, "llm_error", step=step, error=str(exc))
                answer, stop = LLM_UNAVAILABLE_ANSWER, "llm_unavailable"
                break
            except Exception as exc:  # never surface internals to the user
                log.exception("llm_call_failed", step=step, error=str(exc))
                self.tracer.record(cid, "llm_error", step=step, error=repr(exc))
                answer, stop = LLM_UNAVAILABLE_ANSWER, "llm_unavailable"
                break

            usage["input_tokens"] += response.input_tokens
            usage["output_tokens"] += response.output_tokens
            usage["cache_read_tokens"] += response.cache_read_tokens
            usage["cache_write_tokens"] += response.cache_write_tokens
            log.info(
                "llm_step",
                step=step,
                stop_reason=response.stop_reason,
                input_tokens=response.input_tokens,
                output_tokens=response.output_tokens,
            )
            self.tracer.record(
                cid,
                "llm_response",
                step=step,
                stop_reason=response.stop_reason,
                content=response.content,
                input_tokens=response.input_tokens,
                output_tokens=response.output_tokens,
            )
            conv.messages.append({"role": "assistant", "content": response.content})

            tool_uses = [b for b in response.content if b.get("type") == "tool_use"]
            if response.stop_reason == "tool_use" and tool_uses and not limit_reached:
                for b in tool_uses:
                    await emit("tool_call_started", {"name": b["name"], "input": b.get("input", {})})
                step_outcomes = await self.registry.execute_many(
                    [(b["name"], b.get("input") or {}, b["id"]) for b in tool_uses], ctx
                )
                outcomes.extend(step_outcomes)
                results: list[dict[str, Any]] = []
                for o in step_outcomes:
                    self.tracer.record(
                        cid,
                        "tool_call",
                        step=step,
                        tool_name=o.name,
                        input=o.input,
                        output=o.output,
                        ok=o.ok,
                        latency_ms=o.duration_ms,
                    )
                    await emit(
                        "tool_call",
                        {"name": o.name, "input": o.input, "duration_ms": o.duration_ms, "ok": o.ok},
                    )
                    results.append(
                        {"type": "tool_result", "tool_use_id": o.tool_use_id, "content": wrap_tool_result(o)}
                        | ({"is_error": True} if not o.ok else {})
                    )
                if step >= max_steps:
                    results.append({"type": "text", "text": STEP_LIMIT_NOTE})
                conv.messages.append({"role": "user", "content": results})
                continue

            if tool_uses:
                # Cut off (max_tokens) or stopped while calling tools: every tool_use needs a result,
                # or the next request in this conversation is rejected by the API.
                conv.messages.append(
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "tool_result",
                                "tool_use_id": b["id"],
                                "content": TOOL_NOT_RUN,
                                "is_error": True,
                            }
                            for b in tool_uses
                        ],
                    }
                )
            if response.stop_reason == "refusal":
                answer, stop = _text_of(response) or REFUSAL_ANSWER, "refusal"
            elif response.stop_reason == "max_tokens":
                answer, stop = (
                    _text_of(response) or "My answer was cut off. Please ask a narrower question.",
                    "max_tokens",
                )
            else:
                answer = _text_of(response)
                stop = "max_steps" if limit_reached else "final"
            break

        if not answer:
            answer = "I could not produce an answer. Please rephrase your question."

        tool_calls = [
            {"name": o.name, "input": o.input, "duration_ms": o.duration_ms, "ok": o.ok} for o in outcomes
        ]
        sources = collect_sources(outcomes)
        pending = conv.pending_confirmation
        pending_public = pending.public() if pending is not None and not pending.confirmed else None
        conv.turns.append(Turn(role="assistant", text=answer, tool_calls=tool_calls, sources=sources))
        result = AgentResult(
            conversation_id=cid,
            answer=answer,
            sources=sources,
            tool_calls=tool_calls,
            pending_confirmation=pending_public,
            steps=step,
            stop=stop,
            usage=usage,
        )
        self.tracer.record(cid, "final_answer", steps=step, stop=stop, answer=answer, usage=usage)
        log.info("agent_done", steps=step, stop=stop, tool_calls=len(tool_calls), **usage)
        return result
