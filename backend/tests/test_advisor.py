"""Conselheiro de rotina — build_routine_advice: silêncio sem matéria-prima, conselho com
feedback batch, e respeito ao anti-repetição."""

import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone

from nexus_core.memory_atlas import MemoryAtlasStore
from nexus_core.brain import NexusBrain
from nexus_core.proactive.advisor import build_routine_advice

from _fakes import ScriptedChatClient

NOW = datetime(2026, 7, 24, 10, 0, tzinfo=timezone.utc)


class RoutineAdviceTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.store = MemoryAtlasStore(f"{self._tmp.name}/atlas.sqlite3")

    def tearDown(self):
        self._tmp.cleanup()

    def _node(self, ntype, key, label, summary=""):
        con = sqlite3.connect(self.store.db_path)
        con.execute(
            "INSERT INTO graph_nodes (id,type,key,label,color,shape,created_at,updated_at,properties_json) "
            "VALUES (?,?,?,?,'#fff','sphere',?,?,?)",
            (f"{ntype}:{key}", ntype, key, label, NOW.isoformat(), NOW.isoformat(),
             json.dumps({"summary": summary, "status": "open"})),
        )
        con.commit()
        con.close()

    def test_silent_when_no_material(self):
        brain = NexusBrain(client=ScriptedChatClient({"reply": "qualquer coisa"}))
        self.assertIsNone(build_routine_advice(self.store, brain, NOW))

    def test_produces_advice_with_feedback_batch(self):
        self._node("note", "rotina", "Acordo tarde e perco a manhã", summary="tenho dormido tarde")
        self._node("task", "treino", "Treinar")
        brain = NexusBrain(client=ScriptedChatClient({
            "reply": "Notei que você tem perdido as manhãs. Quer que eu te lembre 7h ou 8h?",
            "insights": ["Você registra ideias de manhã mas começa tarde — blocar a manhã ajudaria"],
        }))
        result = build_routine_advice(self.store, brain, NOW)
        self.assertIsNotNone(result)
        text, batch = result
        self.assertTrue(text.startswith("🧭"))
        self.assertIn("manhã", text)
        self.assertIsNotNone(batch)  # tem insight avaliável => batch p/ 👍/👎
        self.assertTrue(self.store.recent_proactive(now=NOW))  # registrado p/ anti-repetição

    def test_anti_repeat_filters_seen_insight(self):
        self._node("note", "x", "nota qualquer", summary="algo")
        insight = "Você começa tarde e blocar a manhã ajudaria bastante"
        self.store.record_proactive_sent(kind="insight", text=insight, batch="pb-old")
        brain = NexusBrain(client=ScriptedChatClient({"reply": "", "insights": [insight]}))
        # reply vazio + único insight já dito => nada novo => silêncio.
        self.assertIsNone(build_routine_advice(self.store, brain, NOW))


if __name__ == "__main__":
    unittest.main()
