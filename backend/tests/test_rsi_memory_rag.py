"""Memória Relevante (RAG lexical) — search_relevant_nodes recupera por relevância, com conteúdo."""

import json
import tempfile
import unittest
import uuid
from pathlib import Path

from datetime import datetime, timedelta, timezone

from nexus_core.memory_atlas import MemoryAtlasStore, _humanize_age


def _seed(store, node_type, key, label, summary="", tags=None, archived=0, updated="t0"):
    props = json.dumps({"summary": summary, "tags": tags or []}, ensure_ascii=False)
    with store._connect() as c:
        c.execute(
            "INSERT INTO graph_nodes (id, type, key, label, color, shape, created_at, updated_at, "
            "properties_json, protected, archived) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (f"{node_type}:{key}-{uuid.uuid4().hex[:6]}", node_type, key, label,
             "#fff", "sphere", "t0", updated, props, 0, archived),
        )


class MemoryRagTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.store = MemoryAtlasStore(Path(self._tmp.name) / "atlas.sqlite3")

    def tearDown(self):
        self._tmp.cleanup()

    def test_retrieves_relevant_with_content(self):
        _seed(self.store, "idea", "micro-rede", "micro-rede da igreja",
              summary="Rafa lidera a micro-rede da igreja às quartas", tags=["igreja"])
        _seed(self.store, "task", "comprar-racao", "comprar ração do cachorro",
              summary="ração acabando")
        out = self.store.search_relevant_nodes("como está a micro-rede da igreja?", limit=5)
        self.assertTrue(out)
        self.assertEqual(out[0]["key"], "idea:micro-rede")
        self.assertIn("lidera", out[0]["summary"])  # devolve CONTEÚDO, não só a key

    def test_irrelevant_query_returns_empty(self):
        _seed(self.store, "idea", "micro-rede", "micro-rede da igreja", summary="igreja")
        self.assertEqual(self.store.search_relevant_nodes("xpto zzz qwerty"), [])

    def test_ranks_more_relevant_first(self):
        _seed(self.store, "note", "futebol", "jogo de futebol", summary="assistir futebol domingo")
        _seed(self.store, "note", "viagem", "viagem de carro", summary="viagem futebol praia domingo")
        out = self.store.search_relevant_nodes("futebol domingo praia viagem", limit=2)
        self.assertEqual(out[0]["key"], "note:viagem")  # casa mais tokens

    def test_empty_query(self):
        _seed(self.store, "idea", "x", "x", summary="y")
        self.assertEqual(self.store.search_relevant_nodes("  "), [])

    def test_excludes_archived_and_raw_memory_nodes(self):
        _seed(self.store, "idea", "igreja-arquivada", "igreja", summary="igreja", archived=1)
        _seed(self.store, "note", "memory:tg:1", "igreja raw", summary="igreja")
        self.assertEqual(self.store.search_relevant_nodes("igreja"), [])

    def test_relevant_memories_carry_temporality(self):
        # Onda 2: cada memória recuperada leva sua IDADE ('quando') e a data ('atualizado_em')
        # pro cérebro pesar recência e não recitar nota velha como se fosse de agora.
        now = datetime(2026, 7, 23, 12, 0, tzinfo=timezone.utc)
        five_days_ago = (now - timedelta(days=5)).isoformat()
        _seed(self.store, "note", "treino", "treino na academia",
              summary="Rafa treina na academia de manhã", updated=five_days_ago)
        out = self.store.search_relevant_nodes("treino academia", limit=3, now=now)
        self.assertTrue(out)
        self.assertEqual(out[0]["quando"], "há 5 dias")
        self.assertEqual(out[0]["atualizado_em"], five_days_ago[:10])


class HumanizeAgeTests(unittest.TestCase):
    def test_buckets(self):
        now = datetime(2026, 7, 23, 12, 0, tzinfo=timezone.utc)
        cases = {
            0: "hoje", 1: "ontem", 3: "há 3 dias", 7: "há 1 semana",
            15: "há 2 semanas", 40: "há 1 mês", 200: "há 6 meses", 400: "há 1 ano",
        }
        for days, expected in cases.items():
            ts = (now - timedelta(days=days)).isoformat()
            self.assertEqual(_humanize_age(ts, now), expected, f"{days}d")

    def test_bad_input_is_empty(self):
        self.assertEqual(_humanize_age("", None), "")
        self.assertEqual(_humanize_age("nao-e-data", None), "")
        self.assertEqual(_humanize_age(None, None), "")


if __name__ == "__main__":
    unittest.main()
