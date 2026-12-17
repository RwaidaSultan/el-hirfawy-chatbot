"""Persistent conversation store (SQLite, standard library only).

Survives restarts and deployments, so a customer can resume a conversation
by `conversation_id` at any time. The whole ConversationState (collected
data, lifecycle status, payload version/hash, emitted key, history) is
stored, hence idempotency keys stay stable across restarts.

Limits (read before production):
- ONE process only: the per-conversation lock is an in-process asyncio lock
  and SQLite is a local file. For several workers/hosts implement the
  ConversationStore interface on Postgres/Redis/MongoDB.
- Needs a writable PERSISTENT disk. It is NOT suitable for serverless
  platforms with an ephemeral filesystem (e.g. Vercel).
"""

import asyncio
import logging
import sqlite3
import threading
import weakref
from datetime import timedelta
from pathlib import Path

from app.models.conversation import ConversationState, utcnow
from app.services.conversation_store import ConversationSummary, summarize

logger = logging.getLogger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    conversation_id TEXT PRIMARY KEY,
    user_id         TEXT,
    status          TEXT NOT NULL,
    state_json      TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_conversations_user
    ON conversations (user_id, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_conversations_updated
    ON conversations (updated_at);
"""


class SQLiteConversationStore:
    def __init__(
        self,
        path: str | Path,
        *,
        retention_days: int = 0,
        clock=utcnow,
    ):
        """retention_days: delete conversations idle longer than this.
        0 keeps them forever."""
        self._clock = clock
        self._retention = (
            timedelta(days=retention_days) if retention_days > 0 else None
        )
        self._locks: "weakref.WeakValueDictionary[str, asyncio.Lock]" = (
            weakref.WeakValueDictionary()
        )
        self._db_lock = threading.Lock()

        if str(path) != ":memory:":
            Path(path).expanduser().parent.mkdir(parents=True, exist_ok=True)

        self._conn = sqlite3.connect(
            str(path),
            check_same_thread=False,
            isolation_level=None,  # autocommit; each statement is atomic
        )
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.executescript(_SCHEMA)
        self.purge_expired()

    # ---------------------------------------------------------- interface

    async def get(self, conversation_id: str) -> ConversationState | None:
        row = await asyncio.to_thread(self._get_row, conversation_id)

        if row is None:
            return None

        try:
            state = ConversationState.model_validate_json(row)
        except Exception:
            # Never crash a customer request because of one bad row.
            logger.error("corrupt conversation row ignored")
            return None

        if self._expired(state):
            await asyncio.to_thread(self._delete, conversation_id)
            return None

        return state

    async def save(self, state: ConversationState) -> None:
        state.updated_at = self._clock()
        await asyncio.to_thread(self._upsert, state)

    def lock(self, conversation_id: str) -> asyncio.Lock:
        lock = self._locks.get(conversation_id)

        if lock is None:
            lock = asyncio.Lock()
            self._locks[conversation_id] = lock

        return lock

    async def list_for_user(
        self,
        user_id: str,
        limit: int = 20,
    ) -> list[ConversationSummary]:
        rows = await asyncio.to_thread(self._list_rows, user_id, limit)
        out: list[ConversationSummary] = []

        for raw in rows:
            try:
                state = ConversationState.model_validate_json(raw)
            except Exception:
                continue

            if not self._expired(state):
                out.append(summarize(state))

        return out

    def close(self) -> None:
        with self._db_lock:
            self._conn.close()

    # ----------------------------------------------------------- maintenance

    def purge_expired(self) -> int:
        if self._retention is None:
            return 0

        cutoff = (self._clock() - self._retention).isoformat()

        with self._db_lock:
            cursor = self._conn.execute(
                "DELETE FROM conversations WHERE updated_at < ?",
                (cutoff,),
            )

        return cursor.rowcount or 0

    def __len__(self) -> int:
        with self._db_lock:
            return self._conn.execute(
                "SELECT COUNT(*) FROM conversations"
            ).fetchone()[0]

    # -------------------------------------------------------------- internals

    def _expired(self, state: ConversationState) -> bool:
        return (
            self._retention is not None
            and self._clock() - state.updated_at > self._retention
        )

    def _get_row(self, conversation_id: str) -> str | None:
        with self._db_lock:
            row = self._conn.execute(
                "SELECT state_json FROM conversations "
                "WHERE conversation_id = ?",
                (conversation_id,),
            ).fetchone()

        return row[0] if row else None

    def _list_rows(self, user_id: str, limit: int) -> list[str]:
        with self._db_lock:
            rows = self._conn.execute(
                "SELECT state_json FROM conversations WHERE user_id = ? "
                "ORDER BY updated_at DESC, rowid DESC LIMIT ?",
                (user_id, max(1, min(limit, 100))),
            ).fetchall()

        return [r[0] for r in rows]

    def _upsert(self, state: ConversationState) -> None:
        with self._db_lock:
            self._conn.execute(
                """
                INSERT INTO conversations
                    (conversation_id, user_id, status, state_json,
                     created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(conversation_id) DO UPDATE SET
                    user_id = excluded.user_id,
                    status = excluded.status,
                    state_json = excluded.state_json,
                    updated_at = excluded.updated_at
                """,
                (
                    state.conversation_id,
                    state.user_id,
                    state.status.value,
                    state.model_dump_json(),
                    state.created_at.isoformat(),
                    state.updated_at.isoformat(),
                ),
            )

    def _delete(self, conversation_id: str) -> None:
        with self._db_lock:
            self._conn.execute(
                "DELETE FROM conversations WHERE conversation_id = ?",
                (conversation_id,),
            )
