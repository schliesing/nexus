"""Fase 4: insights de rotina — contagem determinística de atividades por semana.

Base pro Nexus responder "treinei quantos dias?" sem chutar número.
"""
from __future__ import annotations

import sqlite3
import tempfile
from datetime import datetime, timedelta, timezone

from nexus_core.memory_atlas import MemoryAtlasStore


def _seed(db: str, rows: list[tuple[str, str, str, str]]) -> None:
    con = sqlite3.connect(db)
    for node_type, key, label, ts in rows:
        con.execute(
            "INSERT INTO graph_nodes (id,type,key,label,color,shape,created_at,updated_at,"
            "properties_json,protected,archived) VALUES (?,?,?,?,?,?,?,?,?,0,0)",
            (f"{node_type}:{key}", node_type, key, label, "#fff", "cube", ts, ts, "{}"),
        )
    con.commit()
    con.close()


def test_activity_counts_groups_and_respects_window():
    tmp = tempfile.mkdtemp()
    db = f"{tmp}/atlas.sqlite3"
    atlas = MemoryAtlasStore(db_path=db)
    now = datetime.now(timezone.utc).isoformat()
    old = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
    _seed(db, [
        ("event", "t1", "Academia", now),
        ("event", "t2", "Academia", now),
        ("event", "t3", "Academia", now),
        ("event", "c1", "Corrida", now),
        ("task", "c2", "Corrida", now),
        ("event", "old", "Academia", old),  # fora da janela de 7 dias
    ])
    counts = {c["atividade"]: c["vezes"] for c in atlas.activity_counts(days=7)}
    assert counts["Academia"] == 3  # o de 30 dias atrás não conta
    assert counts["Corrida"] == 2


def test_activity_counts_empty_when_no_activity():
    tmp = tempfile.mkdtemp()
    atlas = MemoryAtlasStore(db_path=f"{tmp}/atlas.sqlite3")
    assert atlas.activity_counts(days=7) == []


def test_behavioral_digest_includes_weekly_summary():
    tmp = tempfile.mkdtemp()
    db = f"{tmp}/atlas.sqlite3"
    atlas = MemoryAtlasStore(db_path=db)
    _seed(db, [("event", "t1", "Academia", datetime.now(timezone.utc).isoformat())])
    digest = atlas.behavioral_digest()
    assert "resumo_semana" in digest
    assert digest["resumo_semana"][0]["atividade"] == "Academia"
