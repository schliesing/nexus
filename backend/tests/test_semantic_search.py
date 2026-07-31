"""Fase 5 — busca semântica no grafo (embeddings persistidos + cosine, fallback lexical).

Usa um embedder FAKE determinístico (sem rede/Ollama) p/ testar o plumbing: migração das
colunas, ranqueamento por cosseno, fallback lexical, backfill amortizado e degradação graciosa.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

from nexus_core.memory_atlas import MemoryAtlasStore


class FakeEmbedder:
    """Embedder determinístico: mapeia temas -> dimensões. Conta chamadas (p/ testar amortização)."""

    def __init__(self) -> None:
        self.calls = 0

    def embed(self, text: str) -> list[float]:
        self.calls += 1
        t = (text or "").lower()
        return [
            1.0 if ("dispensa" in t or "licita" in t or "edital" in t) else 0.0,
            1.0 if ("treino" in t or "academia" in t or "perna" in t) else 0.0,
            1.0 if ("esposa" in t or "casa" in t or "família" in t) else 0.0,
        ]


def _insert_node(store, node_type, key, label, *, summary="", tags=None, embedding=None, embedding_src=None):
    now = datetime.now(timezone.utc).isoformat()
    props = {"summary": summary, "tags": tags or []}
    with store._connect() as c:
        c.execute(
            "INSERT INTO graph_nodes (id, type, key, label, color, shape, created_at, updated_at, "
            "properties_json, protected, archived, embedding_json, embedding_src) "
            "VALUES (?,?,?,?,?,?,?,?,?,0,0,?,?)",
            (f"{node_type}:{key}", node_type, key, label, "#fff", "sphere", now, now,
             json.dumps(props), embedding, embedding_src),
        )


def test_migration_adds_embedding_columns(tmp_path):
    store = MemoryAtlasStore(tmp_path / "m.sqlite3")
    with store._connect() as c:
        cols = {r["name"] for r in c.execute("PRAGMA table_info(graph_nodes)")}
    assert "embedding_json" in cols and "embedding_src" in cols


def test_search_falls_back_to_lexical_without_embedder(tmp_path):
    store = MemoryAtlasStore(tmp_path / "m.sqlite3")
    store._embedder_cache = None  # sem embedder => modo lexical
    _insert_node(store, "task", "publicar-dispensa", "Publicar a dispensa eletrônica")
    _insert_node(store, "task", "treino-perna", "Treino de perna na academia")
    hits = store.search_relevant_nodes("preciso publicar a dispensa")
    assert hits and hits[0]["key"] == "task:publicar-dispensa"


def test_search_semantic_ranks_by_meaning(tmp_path):
    """Prova do valor: acha por SIGNIFICADO mesmo sem sobreposição de palavras."""
    from nexus_core.rsi.embeddings import to_json
    store = MemoryAtlasStore(tmp_path / "m.sqlite3")
    fake = FakeEmbedder()
    store._embedder_cache = fake
    _insert_node(store, "task", "publicar-dispensa", "Item licitatório",
                 embedding=to_json(fake.embed("dispensa")), embedding_src="dispensa")
    _insert_node(store, "task", "treino-perna", "Atividade física",
                 embedding=to_json(fake.embed("treino")), embedding_src="treino")
    # "edital" não aparece em nenhum rótulo, mas é semanticamente o nó de licitação:
    hits = store.search_relevant_nodes("como ficou aquele edital?")
    assert hits[0]["key"] == "task:publicar-dispensa"
    assert hits[0]["score"] > 0.9


def test_backfill_fills_and_is_idempotent(tmp_path):
    store = MemoryAtlasStore(tmp_path / "m.sqlite3")
    store._embedder_cache = FakeEmbedder()
    _insert_node(store, "task", "a", "dispensa eletrônica")
    _insert_node(store, "task", "b", "treino de perna")
    assert store.backfill_embeddings(limit=10) == 2
    with store._connect() as c:
        rows = c.execute("SELECT embedding_json FROM graph_nodes").fetchall()
    assert all(r["embedding_json"] for r in rows)
    assert store.backfill_embeddings(limit=10) == 0  # nada pendente => idempotente


def test_backfill_skips_messages_and_memory_nodes(tmp_path):
    store = MemoryAtlasStore(tmp_path / "m.sqlite3")
    store._embedder_cache = FakeEmbedder()
    _insert_node(store, "message", "msg1", "oi")           # type message: ignorado
    _insert_node(store, "note", "memory:x", "lembrança")   # key memory:*: ignorado
    _insert_node(store, "task", "real", "dispensa")        # este conta
    assert store.backfill_embeddings(limit=10) == 1


def test_upsert_amortizes_when_text_unchanged(tmp_path):
    store = MemoryAtlasStore(tmp_path / "m.sqlite3")
    fake = FakeEmbedder()
    store._embedder_cache = fake
    with store._connect() as c:
        ej1, es1 = store._node_embedding_for_upsert(c, "task:x", "dispensa eletrônica")
        c.execute(
            "INSERT INTO graph_nodes (id,type,key,label,color,shape,created_at,updated_at,"
            "properties_json,protected,archived,embedding_json,embedding_src) "
            "VALUES ('task:x','task','x','l','#fff','sphere','t','t','{}',0,0,?,?)", (ej1, es1),
        )
    calls = fake.calls
    with store._connect() as c:
        ej2, _ = store._node_embedding_for_upsert(c, "task:x", "dispensa eletrônica")
    assert fake.calls == calls and ej2 == ej1  # texto igual => reusou, sem nova chamada
    with store._connect() as c:
        ej3, _ = store._node_embedding_for_upsert(c, "task:x", "treino na academia")
    assert fake.calls == calls + 1 and ej3 != ej1  # texto (de outro tema) mudou => recomputou


def test_search_does_not_crash_when_embedder_raises(tmp_path):
    store = MemoryAtlasStore(tmp_path / "m.sqlite3")

    class Boom:
        def embed(self, text):
            raise RuntimeError("ollama down")

    store._embedder_cache = Boom()
    _insert_node(store, "task", "publicar-dispensa", "Publicar a dispensa")
    hits = store.search_relevant_nodes("publicar dispensa")  # não pode levantar
    assert hits and hits[0]["key"] == "task:publicar-dispensa"
