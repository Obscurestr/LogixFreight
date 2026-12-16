"""In-memory conversation history and pending write-action confirmations."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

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


class ConversationStore:
    def __init__(self) -> None:
        self._items: dict[str, Conversation] = {}

    def get_or_create(self, conversation_id: str | None) -> Conversation:
        if conversation_id and conversation_id in self._items:
            return self._items[conversation_id]
        cid = conversation_id or uuid.uuid4().hex[:12]
        conv = Conversation(conversation_id=cid)
        self._items[cid] = conv
        return conv

    def get(self, conversation_id: str) -> Conversation | None:
        return self._items.get(conversation_id)
