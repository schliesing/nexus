from __future__ import annotations

from contextlib import contextmanager
import json
import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4


@dataclass(frozen=True)
class DueReminder:
    reminder_id: str
    user_id: str
    chat_id: str
    label: str
    due_at: datetime
    lead_minutes: int  # minutos que faltam para o compromisso (0 = na hora)


class ReminderStore:
    """Compromissos com cutucadas proativas. Vive no mesmo SQLite do Atlas.

    Cada reminder tem varios "leads" (ex.: 60, 30, 15 min antes). O scheduler
    pergunta `due(now)` e recebe os leads que ja venceram e ainda nao foram
    disparados; ao disparar, marca o lead como enviado para nao repetir.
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
                CREATE TABLE IF NOT EXISTS reminders (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    chat_id TEXT NOT NULL,
                    label TEXT NOT NULL,
                    due_at TEXT NOT NULL,
                    lead_minutes_json TEXT NOT NULL,
                    fired_leads_json TEXT NOT NULL DEFAULT '[]',
                    done INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                )
                """
            )
            connection.execute("CREATE INDEX IF NOT EXISTS idx_reminders_due ON reminders(done, due_at)")

    def schedule(
        self,
        user_id: str,
        chat_id: str,
        label: str,
        due_at: datetime,
        lead_minutes: list[int] | None = None,
    ) -> str:
        leads = sorted({int(m) for m in (lead_minutes or [60, 30, 15]) if int(m) >= 0}, reverse=True)
        reminder_id = f"rem-{uuid4().hex[:12]}"
        with self._db() as connection:
            connection.execute(
                """
                INSERT INTO reminders (id, user_id, chat_id, label, due_at, lead_minutes_json, fired_leads_json, done, created_at)
                VALUES (?, ?, ?, ?, ?, ?, '[]', 0, ?)
                """,
                (
                    reminder_id,
                    user_id,
                    chat_id,
                    label,
                    due_at.replace(microsecond=0).isoformat(),
                    json.dumps(leads),
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
        return reminder_id

    def due(self, now: datetime, grace_minutes: int = 10) -> list[DueReminder]:
        """Return lead-fires that are due at `now` and not yet sent, then mark them sent."""
        fires: list[DueReminder] = []
        with self._db() as connection:
            rows = connection.execute(
                "SELECT * FROM reminders WHERE done = 0 ORDER BY due_at"
            ).fetchall()
            for row in rows:
                due_at = datetime.fromisoformat(row["due_at"])
                leads = json.loads(row["lead_minutes_json"] or "[]")
                fired = set(json.loads(row["fired_leads_json"] or "[]"))
                newly_fired = list(fired)
                for lead in leads:
                    if lead in fired:
                        continue
                    fire_at = due_at - timedelta(minutes=lead)
                    # Dispara se ja passou da hora do lead, mas dentro da janela de tolerancia.
                    if fire_at <= now <= fire_at + timedelta(minutes=grace_minutes):
                        fires.append(
                            DueReminder(
                                reminder_id=row["id"],
                                user_id=row["user_id"],
                                chat_id=row["chat_id"],
                                label=row["label"],
                                due_at=due_at,
                                lead_minutes=lead,
                            )
                        )
                        newly_fired.append(lead)
                done = 1 if now >= due_at + timedelta(minutes=grace_minutes) else 0
                if newly_fired != list(fired) or done:
                    connection.execute(
                        "UPDATE reminders SET fired_leads_json = ?, done = ? WHERE id = ?",
                        (json.dumps(sorted(set(newly_fired), reverse=True)), done, row["id"]),
                    )
        return fires

    def cancel_matching(self, label_slug: str) -> int:
        """Cancela (done=1) lembretes cujo label casa com o slug do assunto.

        Usado quando um compromisso e concluido/apagado para nao cutucar depois.
        """
        from ..identity import slugify

        target = (label_slug or "").strip().lower()
        if not target:
            return 0
        cancelled = 0
        with self._db() as connection:
            rows = connection.execute("SELECT id, label FROM reminders WHERE done = 0").fetchall()
            for row in rows:
                label_slugged = slugify(row["label"])
                if target in label_slugged or label_slugged in target:
                    connection.execute("UPDATE reminders SET done = 1 WHERE id = ?", (row["id"],))
                    cancelled += 1
        return cancelled

    def upcoming(self, user_id: str, now: datetime, within_hours: int = 24) -> list[DueReminder]:
        horizon = now + timedelta(hours=within_hours)
        with self._db() as connection:
            rows = connection.execute(
                "SELECT * FROM reminders WHERE done = 0 AND user_id = ? ORDER BY due_at",
                (user_id,),
            ).fetchall()
        result: list[DueReminder] = []
        for row in rows:
            due_at = datetime.fromisoformat(row["due_at"])
            if now <= due_at <= horizon:
                result.append(
                    DueReminder(
                        reminder_id=row["id"],
                        user_id=row["user_id"],
                        chat_id=row["chat_id"],
                        label=row["label"],
                        due_at=due_at,
                        lead_minutes=0,
                    )
                )
        return result
