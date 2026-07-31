from __future__ import annotations

from contextlib import contextmanager
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from ..brain.context import ConversationTurn


class ConversationStore:
    """Memoria conversacional curta de cada usuario, no mesmo SQLite do Atlas.

    Sem isso o cerebro nunca ve o que foi dito antes — por isso o bot antigo
    "nao prestava atencao". Aqui guardamos as ultimas trocas para alimentar o
    contexto do cerebro.
    """

    def __init__(self, db_path: str | os.PathLike[str] | None = None):
        self.db_path = Path(db_path or os.getenv("NEXUS_MEMORY_DB", "/data/memory-atlas.sqlite3"))
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        return connection

    @contextmanager
    def _db(self):
        """Commit-no-sucesso + close garantido (with de sqlite3 não fecha o FD)."""
        connection = self._connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._db() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS conversation_turns (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    text TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_turns_user ON conversation_turns(user_id, id)"
            )

    def append(self, user_id: str, role: str, text: str) -> None:
        if not text.strip():
            return
        with self._db() as connection:
            connection.execute(
                "INSERT INTO conversation_turns (user_id, role, text, created_at) VALUES (?, ?, ?, ?)",
                (user_id, role, text.strip(), datetime.now(timezone.utc).isoformat()),
            )

    def recent_all(self, limit: int = 60) -> list[ConversationTurn]:
        """Últimas trocas de todos os usuários (na prática, mono-usuário) — evidência
        pra faxina de tarefas cruzar 'o que está parado' com 'o que o Rafa disse que fez'."""
        with self._db() as connection:
            rows = connection.execute(
                "SELECT role, text, created_at FROM conversation_turns ORDER BY id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        turns = [ConversationTurn(role=row["role"], text=row["text"], created_at=row["created_at"]) for row in rows]
        turns.reverse()
        return turns

    def recent(self, user_id: str, limit: int = 12) -> list[ConversationTurn]:
        with self._db() as connection:
            rows = connection.execute(
                """
                SELECT role, text, created_at
                FROM conversation_turns
                WHERE user_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (user_id, limit),
            ).fetchall()
        turns = [ConversationTurn(role=row["role"], text=row["text"], created_at=row["created_at"]) for row in rows]
        turns.reverse()
        return turns
