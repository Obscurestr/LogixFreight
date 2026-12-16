"""Conversation history and pending write-action confirmations (in memory, or Redis when serverless)."""

from __future__ import annotations

import json
import re
import time
import uuid
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

import httpx

_AFFIRMATIVE = re.compile(
    r"^\s*(yes|y|yep|yeah|confirm(ed)?|ok(ay)?|sure|go ahead|do it|please do|proceed|approved?)\b[\s.!]*",
    re.IGNORECASE,
)


def is_affirmative(message: str) -> bool:
    """True when a user message is a plain confirmation such as 'yes' or 'confirm'."""
    return bool(_AFFIRMATIVE.match(message)) and len(message.strip()) <= 60


@dataclass
class PendingConfirmation:
    tool: str
    tracking_id: str
    arguments: dict[str, Any]
    confirmed: bool = False
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def public(self) -> dict[str, Any]:
        return {"action": self.tool, "tracking_id": self.tracking_id, **self.arguments}


@dataclass
class Turn:
    role: str  # "user" | "assistant"
    text: str
    at: datetime = field(default_factory=lambda: datetime.now(UTC))
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    sources: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class Conversation:
    conversation_id: str
    # Full Anthropic message list (including tool_use/tool_result blocks) sent to the LLM.
    messages: list[dict[str, Any]] = field(default_factory=list)
    # Human-readable history for GET /conversations/{id}.
    turns: list[Turn] = field(default_factory=list)
    pending_confirmation: PendingConfirmation | None = None

    def begin_user_turn(self, message: str, confirm: bool | None = None) -> str | None:
        """Record a user message and resolve a pending confirmation.

        A pending action only survives into the very next user message: `confirm=True/False` comes
        from the UI buttons, otherwise the message text decides. Returns "confirmed", "declined" or None.
        """
        status: str | None = None
        pending = self.pending_confirmation
        if pending is not None and not pending.confirmed:
            accepted = confirm if confirm is not None else is_affirmative(message)
            if accepted:
                pending.confirmed = True
                status = "confirmed"
            else:
                self.pending_confirmation = None
                status = "declined"
        elif pending is not None:
            # Confirmed earlier but never executed - it does not carry over another turn.
            self.pending_confirmation = None
        self.turns.append(Turn(role="user", text=message))
        return status

    def to_json(self) -> str:
        return json.dumps(asdict(self), default=_encode_datetime, ensure_ascii=False)

    @classmethod
    def from_json(cls, raw: str) -> Conversation:
        data = json.loads(raw)
        pending = data.get("pending_confirmation")
        if pending:
            pending = {**pending, "created_at": datetime.fromisoformat(pending["created_at"])}
        return cls(
            conversation_id=data["conversation_id"],
            messages=data["messages"],
            turns=[Turn(**{**t, "at": datetime.fromisoformat(t["at"])}) for t in data["turns"]],
            pending_confirmation=PendingConfirmation(**pending) if pending else None,
        )


def _encode_datetime(value: Any) -> str:
    if isinstance(value, datetime):
        return value.isoformat()
    raise TypeError(f"Cannot serialise {type(value).__name__}")


def new_conversation_id() -> str:
    return uuid.uuid4().hex[:12]


class ConversationStoreError(RuntimeError):
    """The conversation storage backend could not be reached."""


class ConversationStore(Protocol):
    async def get_or_create(self, conversation_id: str | None) -> Conversation: ...

    async def get(self, conversation_id: str) -> Conversation | None: ...

    async def save(self, conversation: Conversation) -> None: ...

    @property
    def backend(self) -> str: ...


class InMemoryConversationStore:
    """Conversations in process memory, bounded so a long-running server does not grow without limit.

    Entries expire `ttl_s` seconds after their last use, and beyond `max_items` the least recently
    used conversation is dropped.
    """

    backend = "memory"

    def __init__(
        self,
        max_items: int = 1000,
        ttl_s: float | None = 24 * 3600,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.max_items = max(1, max_items)
        self.ttl_s = ttl_s
        self._clock = clock
        self._items: OrderedDict[str, tuple[float, Conversation]] = OrderedDict()

    def _prune(self) -> None:
        if self.ttl_s is not None:
            cutoff = self._clock() - self.ttl_s
            while self._items and next(iter(self._items.values()))[0] < cutoff:
                self._items.popitem(last=False)
        while len(self._items) > self.max_items:
            self._items.popitem(last=False)

    def _touch(self, conversation: Conversation) -> None:
        self._items[conversation.conversation_id] = (self._clock(), conversation)
        self._items.move_to_end(conversation.conversation_id)

    async def get_or_create(self, conversation_id: str | None) -> Conversation:
        self._prune()
        if conversation_id and conversation_id in self._items:
            conv = self._items[conversation_id][1]
        else:
            conv = Conversation(conversation_id=conversation_id or new_conversation_id())
        self._touch(conv)
        self._prune()
        return conv

    async def get(self, conversation_id: str) -> Conversation | None:
        self._prune()
        item = self._items.get(conversation_id)
        return item[1] if item else None

    async def save(self, conversation: Conversation) -> None:
        self._touch(conversation)
        self._prune()

    def __len__(self) -> int:
        return len(self._items)


class RedisConversationStore:
    """Conversations as JSON in Redis via the Upstash REST API, so any serverless instance can continue them.

    The pending confirmation is stored server-side with the conversation, so a client cannot alter the
    arguments it confirms.
    """

    backend = "redis"
    KEY_PREFIX = "logix:conversation:"

    def __init__(
        self,
        url: str,
        token: str,
        ttl_s: int = 24 * 3600,
        timeout_s: float = 5.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.ttl_s = ttl_s
        self._client = httpx.AsyncClient(
            base_url=url.rstrip("/"),
            headers={"Authorization": f"Bearer {token}"},
            timeout=timeout_s,
            transport=transport,
        )

    async def _command(self, *args: str | int) -> Any:
        try:
            resp = await self._client.post("/", json=[str(a) for a in args])
            resp.raise_for_status()
            body = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise ConversationStoreError(f"Redis {args[0]} failed: {exc.__class__.__name__}") from exc
        if "error" in body:
            raise ConversationStoreError(f"Redis {args[0]} failed: {body['error']}")
        return body.get("result")

    async def get(self, conversation_id: str) -> Conversation | None:
        raw = await self._command("GET", self.KEY_PREFIX + conversation_id)
        return Conversation.from_json(raw) if raw else None

    async def get_or_create(self, conversation_id: str | None) -> Conversation:
        if conversation_id:
            existing = await self.get(conversation_id)
            if existing is not None:
                return existing
        return Conversation(conversation_id=conversation_id or new_conversation_id())

    async def save(self, conversation: Conversation) -> None:
        await self._command(
            "SET", self.KEY_PREFIX + conversation.conversation_id, conversation.to_json(), "EX", self.ttl_s
        )

    async def aclose(self) -> None:
        await self._client.aclose()
