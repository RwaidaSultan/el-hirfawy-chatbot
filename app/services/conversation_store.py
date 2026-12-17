"""Conversation persistence.

`ConversationStore` is the interface. `InMemoryConversationStore` is the
default implementation: fast and dependency-free, BUT state is lost on restart
and is not shared between worker processes. For production persistence, either
let the main backend own the history or implement this interface on Redis/DB.
Run a single uvicorn worker while using the in-memory store.
"""

import asyncio
from collections import OrderedDict
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from typing import AsyncIterator, Protocol

from dataclasses import dataclass

from app.models.conversation import ConversationState, utcnow


@dataclass
class ConversationSummary:
    conversation_id: str
    status: str
    service_name: str | None
    last_message: str | None
    created_at: datetime
    updated_at: datetime


def summarize(state: ConversationState) -> ConversationSummary:
    last = state.history[-1].content if state.history else None

    return ConversationSummary(
        conversation_id=state.conversation_id,
        status=state.status.value,
        service_name=state.data.service_name,
        last_message=(" ".join(last.split())[:120] if last else None),
        created_at=state.created_at,
        updated_at=state.updated_at,
    )


class ConversationStore(Protocol):
    async def get(self, conversation_id: str) -> ConversationState | None: ...

    async def save(self, state: ConversationState) -> None: ...

    def lock(self, conversation_id: str) -> "asyncio.Lock": ...

    async def list_for_user(
        self, user_id: str, limit: int = 20
    ) -> list[ConversationSummary]: ...


class InMemoryConversationStore:
    def __init__(self, ttl_seconds: int = 6 * 3600, max_conversations: int = 10000, clock=utcnow):
        self._ttl = timedelta(seconds=ttl_seconds)
        self._max = max_conversations
        self._clock = clock
        self._items: OrderedDict[str, ConversationState] = OrderedDict()
        self._locks: dict[str, asyncio.Lock] = {}

    async def get(self, conversation_id: str) -> ConversationState | None:
        state = self._items.get(conversation_id)
        if state is None:
            return None
        if self._clock() - state.updated_at > self._ttl:
            self._drop(conversation_id)
            return None
        # Return a copy so a failed request can never half-mutate stored state.
        return state.model_copy(deep=True)

    async def save(self, state: ConversationState) -> None:
        state.updated_at = self._clock()
        self._items[state.conversation_id] = state.model_copy(deep=True)
        self._items.move_to_end(state.conversation_id)
        self._evict()

    async def list_for_user(
        self, user_id: str, limit: int = 20
    ) -> list[ConversationSummary]:
        mine = [
            st
            for st in self._items.values()
            if st.user_id == user_id
            and self._clock() - st.updated_at <= self._ttl
        ]
        mine.sort(key=lambda st: st.updated_at, reverse=True)
        return [summarize(st) for st in mine[: max(1, min(limit, 100))]]

    def lock(self, conversation_id: str) -> asyncio.Lock:
        """Per-conversation lock: serializes messages of ONE conversation only."""
        lock = self._locks.get(conversation_id)
        if lock is None:
            lock = self._locks[conversation_id] = asyncio.Lock()
        return lock

    # -------------------------------------------------------------- internals
    def _drop(self, conversation_id: str) -> None:
        self._items.pop(conversation_id, None)
        lock = self._locks.get(conversation_id)
        if lock is not None and not lock.locked():
            self._locks.pop(conversation_id, None)

    def _evict(self) -> None:
        now = self._clock()
        # Oldest first (OrderedDict keeps least-recently-saved at the front).
        for cid in list(self._items):
            if len(self._items) <= self._max and now - self._items[cid].updated_at <= self._ttl:
                break
            self._drop(cid)

    def __len__(self) -> int:
        return len(self._items)
