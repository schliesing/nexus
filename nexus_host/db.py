"""Acesso do worker-host à fila (SQLite bind-mount). Transações curtas, WAL-aware.

O container é quem cria o schema; o host só LÊ propostas/jobs e ESCREVE status/resultado. Nunca
cria tabela. Fail-safe: erros não derrubam o loop (o worker segue e tenta no próximo tick).
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from typing import Any

from . import config


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(str(config.DB_PATH), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=8000")
    return conn


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def approved_self_edits() -> list[dict]:
    """Propostas de auto-edição APROVADAS pelo Maestro, aguardando o host aplicar."""
    try:
        with _connect() as conn:
            rows = conn.execute(
                "SELECT id, target_path, reason, content, content_hash, status "
                "FROM self_edit_proposals WHERE status = 'approved' ORDER BY ts ASC"
            ).fetchall()
        return [dict(r) for r in rows]
    except Exception:
        return []


def set_self_edit_status(proposal_id: str, status: str) -> None:
    try:
        with _connect() as conn:
            conn.execute(
                "UPDATE self_edit_proposals SET status = ? WHERE id = ?", (status, proposal_id)
            )
    except Exception:
        pass


def claim_sandbox_jobs() -> list[dict]:
    """Jobs de sandbox pendentes; marca 'claimed' pra não pegar 2x. Best-effort."""
    try:
        with _connect() as conn:
            rows = conn.execute(
                "SELECT id, op, language, payload_json FROM sandbox_jobs "
                "WHERE status = 'pending' ORDER BY ts ASC LIMIT 5"
            ).fetchall()
            jobs = [dict(r) for r in rows]
            for j in jobs:
                conn.execute(
                    "UPDATE sandbox_jobs SET status='claimed', claimed_at=? WHERE id=? AND status='pending'",
                    (_now(), j["id"]),
                )
        return jobs
    except Exception:
        return []


def finish_sandbox_job(job_id: str, *, ok: bool, result: dict) -> None:
    try:
        with _connect() as conn:
            conn.execute(
                "UPDATE sandbox_jobs SET status=?, finished_at=?, result_json=? WHERE id=?",
                ("done" if ok else "failed", _now(), json.dumps(result)[:4000], job_id),
            )
    except Exception:
        pass


def host_event(event_type: str, details: dict[str, Any], *, ok: int = 1, severity: str = "info") -> None:
    """Registra uma ação do host na tabela events (pro Maestro ver no boletim). Best-effort;
    detalhes já vêm sem segredo (o host nunca loga conteúdo/segredo cru)."""
    try:
        with _connect() as conn:
            cols = [r[1] for r in conn.execute("PRAGMA table_info(events)")]
            if "id" not in cols:
                return
            conn.execute(
                "INSERT INTO events (id, ts, site, component, event_type, severity, ok, details_json) "
                "VALUES (?, ?, 'host', 'nexus_host', ?, ?, ?, ?)",
                (f"hev-{_now()}-{event_type}", _now(), event_type, severity, ok,
                 json.dumps(details, ensure_ascii=False)[:2000]),
            )
    except Exception:
        pass
