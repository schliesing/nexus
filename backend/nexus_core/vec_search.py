"""Fase 5 — busca semântica acelerada por sqlite-vec (KNN) em vez do scan O(n) em Python.

Autocontido e OPCIONAL: `search_relevant_nodes` só usa isto quando NEXUS_SQLITE_VEC_ENABLED=true.
Qualquer falha (extensão ausente, dim divergente, erro de sync) retorna None => o chamador cai no
scan atual. O índice `vec_nodes` é reconstruído LAZY quando fica dessincronizado dos embeddings
persistidos (contagem diferente) — assim não precisa costurar sync em todo caminho de escrita.
"""

from __future__ import annotations

import sqlite3

from .rsi.embeddings import from_json


def sqlite_vec_available() -> bool:
    """True se o pacote sqlite_vec carrega neste Python/SQLite. Best-effort, nunca levanta."""
    try:
        import sqlite_vec

        conn = sqlite3.connect(":memory:")
        try:
            conn.enable_load_extension(True)
            sqlite_vec.load(conn)
        finally:
            conn.close()
        return True
    except Exception:
        return False


def knn_relevant_node_ids(db_path: str, query_vec, *, k: int = 24) -> list[str] | None:
    """Top-k ids de nós mais próximos de `query_vec` por KNN vetorial. None em qualquer problema
    (=> o chamador usa o scan lexical/cosseno atual). Reconstrói o índice se estiver defasado."""
    if not query_vec:
        return None
    dim = len(query_vec)
    if dim <= 0:
        return None
    conn = None
    try:
        import sqlite_vec

        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        conn.enable_load_extension(True)
        sqlite_vec.load(conn)
        conn.enable_load_extension(False)
        conn.execute(
            f"CREATE VIRTUAL TABLE IF NOT EXISTS vec_nodes USING vec0(node_id TEXT PRIMARY KEY, embedding float[{dim}])"
        )
        # Fonte-da-verdade: os embeddings persistidos nos nós vivos. Se a contagem no índice
        # difere, reconstrói (barato num grafo pequeno; amortizado num grande — só quando muda).
        src = conn.execute(
            "SELECT id, embedding_json FROM graph_nodes "
            "WHERE archived = 0 AND embedding_json IS NOT NULL AND key NOT LIKE 'memory:%' "
            "AND type NOT IN ('message')"
        ).fetchall()
        want: dict[str, list[float]] = {}
        for row in src:
            vec = from_json(row["embedding_json"])
            if vec and len(vec) == dim:
                want[row["id"]] = vec
        if not want:
            return None
        have = conn.execute("SELECT count(*) FROM vec_nodes").fetchone()[0]
        if have != len(want):
            conn.execute("DELETE FROM vec_nodes")
            conn.executemany(
                "INSERT INTO vec_nodes(node_id, embedding) VALUES (?, ?)",
                [(nid, sqlite_vec.serialize_float32(v)) for nid, v in want.items()],
            )
        rows = conn.execute(
            "SELECT node_id FROM vec_nodes WHERE embedding MATCH ? ORDER BY distance LIMIT ?",
            (sqlite_vec.serialize_float32(query_vec), int(max(k, 1))),
        ).fetchall()
        return [r["node_id"] for r in rows]
    except Exception:
        return None
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
