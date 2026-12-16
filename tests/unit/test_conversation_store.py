"""In-memory conversation store: bounded size and expiry for long-running servers."""

from __future__ import annotations

from agent.memory import InMemoryConversationStore


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


async def test_least_recently_used_conversation_is_dropped() -> None:
    store = InMemoryConversationStore(max_items=2, ttl_s=None)
    a = await store.get_or_create(None)
    b = await store.get_or_create(None)
    await store.save(a)  # a is now the most recently used
    c = await store.get_or_create(None)
    assert len(store) == 2
    assert await store.get(b.conversation_id) is None
    assert await store.get(a.conversation_id) is a
    assert await store.get(c.conversation_id) is c


async def test_conversations_expire_after_ttl() -> None:
    clock = Clock()
    store = InMemoryConversationStore(ttl_s=60, clock=clock)
    old = await store.get_or_create(None)
    clock.t = 30
    fresh = await store.get_or_create(None)
    clock.t = 61
    assert await store.get(old.conversation_id) is None
    assert await store.get(fresh.conversation_id) is fresh


async def test_existing_conversation_is_returned_and_kept_alive() -> None:
    clock = Clock()
    store = InMemoryConversationStore(ttl_s=60, clock=clock)
    conv = await store.get_or_create("abc")
    clock.t = 50
    assert await store.get_or_create("abc") is conv  # refreshes its expiry
    clock.t = 100
    assert await store.get("abc") is conv
