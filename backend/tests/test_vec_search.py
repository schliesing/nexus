"""Fase 5 — sqlite-vec: KNN quando a extensão existe; fallback seguro quando não."""

import json
import os
import sqlite3
import tempfile
import unittest

from nexus_core.memory_atlas import MemoryAtlasStore
from nexus_core.rsi.embeddings import to_json
from nexus_core.vec_search import knn_relevant_node_ids, sqlite_vec_available


def _seed_embedded(store, node_id, ntype, key, label, vec):
    con = sqlite3.connect(store.db_path)
    con.execute(
        "INSERT INTO graph_nodes (id,type,key,label,color,shape,created_at,updated_at,"
        "properties_json,embedding_json,archived) VALUES (?,?,?,?,'#fff','sphere','t','t','{}',?,0)",
        (node_id, ntype, key, label, to_json(vec)),
    )
    con.commit()
    con.close()


class VecFallbackTests(unittest.TestCase):
    def test_knn_returns_none_when_extension_absent(self):
        if sqlite_vec_available():
            self.skipTest("extensão presente neste ambiente; caso de ausência não se aplica")
        self.assertIsNone(knn_relevant_node_ids(":memory:", [0.1, 0.2, 0.3, 0.4]))

    def test_search_never_breaks_with_flag_on(self):
        # Flag ligada, sem embedder no teste (q_vec=None) => nem tenta o vec; scan lexical normal.
        os.environ["NEXUS_SQLITE_VEC_ENABLED"] = "true"
        try:
            with tempfile.TemporaryDirectory() as tmp:
                store = MemoryAtlasStore(f"{tmp}/atlas.sqlite3")
                _seed_embedded(store, "note:igreja", "note", "igreja", "igreja da micro-rede", [0.1] * 4)
                out = store.search_relevant_nodes("igreja")  # não pode levantar
                self.assertTrue(any(o["key"] == "note:igreja" for o in out))
        finally:
            os.environ.pop("NEXUS_SQLITE_VEC_ENABLED", None)


@unittest.skipUnless(sqlite_vec_available(), "sqlite-vec não instalado neste ambiente")
class VecKnnTests(unittest.TestCase):
    def test_knn_returns_nearest_first(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = MemoryAtlasStore(f"{tmp}/atlas.sqlite3")
            _seed_embedded(store, "note:a", "note", "a", "A", [1.0, 0.0, 0.0, 0.0])
            _seed_embedded(store, "note:b", "note", "b", "B", [0.0, 1.0, 0.0, 0.0])
            _seed_embedded(store, "note:c", "note", "c", "C", [0.0, 0.0, 1.0, 0.0])
            ids = knn_relevant_node_ids(store.db_path, [0.9, 0.1, 0.0, 0.0], k=2)
            self.assertIsNotNone(ids)
            self.assertEqual(ids[0], "note:a")  # mais próximo do vetor da consulta


if __name__ == "__main__":
    unittest.main()
