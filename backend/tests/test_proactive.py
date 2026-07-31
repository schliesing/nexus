import tempfile
import unittest
from datetime import datetime

from nexus_core.brain import BrainContext, NexusBrain
from nexus_core.proactive import ReminderStore, humanized_nudge
from nexus_core.proactive.pulse import build_daily_pulse
from nexus_core.graph import IntelligenceGraph

from _fakes import ScriptedChatClient


class ReminderStoreTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.store = ReminderStore(f"{self._tmp.name}/atlas.sqlite3")

    def tearDown(self):
        self._tmp.cleanup()

    def test_fires_each_lead_once_in_order(self):
        due_at = datetime(2026, 6, 19, 10, 30)
        self.store.schedule("u1", "123", "academia", due_at, [60, 30, 15])

        fires_60 = self.store.due(datetime(2026, 6, 19, 9, 31))
        self.assertEqual([f.lead_minutes for f in fires_60], [60])
        # Nao repete o mesmo lead.
        self.assertEqual(self.store.due(datetime(2026, 6, 19, 9, 35)), [])

        fires_30 = self.store.due(datetime(2026, 6, 19, 10, 1))
        self.assertEqual([f.lead_minutes for f in fires_30], [30])

        fires_15 = self.store.due(datetime(2026, 6, 19, 10, 16))
        self.assertEqual([f.lead_minutes for f in fires_15], [15])

    def test_marks_done_after_due_time(self):
        self.store.schedule("u1", "123", "consulta", datetime(2026, 6, 19, 10, 0), [15])
        self.store.due(datetime(2026, 6, 19, 10, 30))  # passa da hora + tolerancia
        self.assertEqual(self.store.due(datetime(2026, 6, 19, 11, 0)), [])

    def test_nudges_are_humanized_and_label_aware(self):
        self.store.schedule("u1", "123", "academia", datetime(2026, 6, 19, 10, 30), [30])
        fire = self.store.due(datetime(2026, 6, 19, 10, 1))[0]
        text = humanized_nudge(fire)
        self.assertIn("academia", text.lower())
        self.assertIn("10:30", text)


class DailyPulseTests(unittest.TestCase):
    def test_pulse_uses_graph_and_returns_text(self):
        graph = IntelligenceGraph()
        graph.add_node("task", "t1", "Enviar documentos ao comandante")
        graph.add_node("project", "Nexus", "Nexus")
        brain = NexusBrain(
            client=ScriptedChatClient(
                {
                    "reply": "Bom dia, Rafa! Foco em fechar os documentos hoje.",
                    "intent": "command",
                    "insights": ["Os documentos estão parados há dias — prioriza pela manhã."],
                }
            )
        )
        text = build_daily_pulse(brain, graph, datetime(2026, 6, 19, 8, 0))
        self.assertIsNotNone(text)
        self.assertIn("Bom dia", text)
        self.assertIn("documentos", text)

    def test_pulse_is_none_when_graph_empty(self):
        brain = NexusBrain(client=ScriptedChatClient({"reply": "x"}))
        self.assertIsNone(build_daily_pulse(brain, IntelligenceGraph(), datetime(2026, 6, 19, 8, 0)))


class ConsolidationTests(unittest.TestCase):
    def setUp(self):
        import sqlite3
        from nexus_core.memory_atlas import MemoryAtlasStore

        self._tmp = tempfile.TemporaryDirectory()
        self.store = MemoryAtlasStore(f"{self._tmp.name}/atlas.sqlite3")
        con = sqlite3.connect(self.store.db_path)
        for nid, t, k, label in [
            ("person:rafael", "person", "rafael", "Rafael"),
            ("event:jogo|2026-06-19", "event", "jogo|2026-06-19", "Jogo do Brasil"),
            ("note:treino-feito", "note", "treino-feito", "Treinei e voltei pra descansar antes do jogo"),
        ]:
            con.execute(
                "INSERT INTO graph_nodes (id,type,key,label,color,shape,created_at,updated_at,properties_json) "
                "VALUES (?,?,?,?,'#fff','sphere','t','t','{}')",
                (nid, t, k, label),
            )
        con.commit()
        con.close()

    def tearDown(self):
        self._tmp.cleanup()

    def test_connect_existing_links_only_real_nodes(self):
        n = self.store.connect_existing([
            ("note:treino-feito", "relates_to", "event:jogo|2026-06-19"),  # ambos existem
            ("note:treino-feito", "involves", "person:fantasma"),          # alvo não existe
        ])
        self.assertEqual(n, 1)

    def test_consolidate_memory_reconnects_loose_note(self):
        from nexus_core.brain import NexusBrain
        from nexus_core.proactive import consolidate_memory

        brain = NexusBrain(client=ScriptedChatClient({
            "reply": "",
            "graph_links": [
                {"source": "note:treino-feito", "relation": "relates_to", "target": "event:jogo|2026-06-19"},
                {"source": "person:rafael", "relation": "involves", "target": "event:jogo|2026-06-19"},
            ],
        }))
        stats = consolidate_memory(self.store, brain, datetime(2026, 6, 19, 12, 0))
        self.assertEqual(stats["linked"], 2)


class ProactiveAntiRepeatTests(unittest.TestCase):
    def setUp(self):
        import sqlite3
        from nexus_core.memory_atlas import MemoryAtlasStore

        self._tmp = tempfile.TemporaryDirectory()
        self.store = MemoryAtlasStore(f"{self._tmp.name}/atlas.sqlite3")
        con = sqlite3.connect(self.store.db_path)  # um task aberto p/ o digest não vir vazio
        con.execute(
            "INSERT INTO graph_nodes (id,type,key,label,color,shape,created_at,updated_at,properties_json) "
            "VALUES ('task:docs','task','docs','Enviar documentos','#fff','sphere','t','t','{}')"
        )
        con.commit()
        con.close()

    def tearDown(self):
        self._tmp.cleanup()

    def test_is_proactive_repeat_lexical(self):
        self.store.record_proactive_sent(kind="insight", text="Os documentos estão parados há dias, prioriza")
        # Quase idêntico => repetido.
        self.assertTrue(self.store.is_proactive_repeat("Os documentos estão parados há dias, prioriza pela manhã"))
        # Assunto diferente => não é repeat.
        self.assertFalse(self.store.is_proactive_repeat("Comprar ração do cachorro no mercado"))
        # Nada registrado ainda p/ este texto novo, base vazia de outro dia => False conservador.
        self.assertFalse(self.store.is_proactive_repeat("Ligar para o contador sobre o imposto"))

    def test_coach_message_suppresses_repeated_insight(self):
        from nexus_core.proactive.insights import build_coach_message

        brain = NexusBrain(client=ScriptedChatClient({
            "reply": "", "intent": "command",
            "insights": ["Os documentos estão parados há dias, prioriza"],
        }))
        first = build_coach_message(self.store, brain, datetime(2026, 6, 19, 8, 0), coach_mode=True)
        self.assertIsNotNone(first)
        text, batch = first
        self.assertIn("documentos", text)
        self.assertIsNotNone(batch)  # insight avaliável => tem batch p/ o 👍/👎
        # Registrou o que mandou.
        self.assertTrue(self.store.recent_proactive(now=datetime(2026, 6, 19, 8, 5)))
        # Segunda rodada com o MESMO insight => repetido => silêncio (não repete).
        second = build_coach_message(self.store, brain, datetime(2026, 6, 20, 8, 0), coach_mode=True)
        self.assertIsNone(second)

    def test_feedback_records_and_feeds_learning(self):
        from nexus_core.proactive.insights import build_coach_message

        brain = NexusBrain(client=ScriptedChatClient({
            "reply": "", "intent": "command",
            "insights": ["Os documentos estão parados há dias, prioriza"],
        }))
        _, batch = build_coach_message(self.store, brain, datetime(2026, 6, 19, 8, 0), coach_mode=True)
        # Rafa marca 👎 => grava no batch inteiro e vira sinal de aprendizado.
        self.assertGreaterEqual(self.store.set_proactive_feedback(batch, "down"), 1)
        fb = self.store.recent_proactive_feedback(now=datetime(2026, 6, 19, 9, 0))
        self.assertTrue(any("documentos" in t for t in fb["down"]))
        self.assertEqual(fb["up"], [])

    def test_feedback_callback_parse_and_handle(self):
        from nexus_core.proactive.approvals import (
            feedback_keyboard, handle_feedback_action, parse_callback,
        )
        data_up = feedback_keyboard("pb-abc123")["inline_keyboard"][0][0]["callback_data"]
        self.assertEqual(parse_callback(data_up), ("fb", "up", "pb-abc123"))
        self.store.record_proactive_sent(kind="insight", text="observacao util", batch="pb-xyz")
        msg = handle_feedback_action(self.store, "up", "pb-xyz")
        self.assertIn("👍", msg)
        self.assertEqual(self.store.recent_proactive_feedback()["up"], ["observacao util"])


class BrainFallbackTests(unittest.TestCase):
    def test_invalid_json_falls_back_to_warm_reply(self):
        brain = NexusBrain(client=ScriptedChatClient("isso não é json"))
        decision = brain.think(BrainContext(message_text="oi", now=datetime(2026, 6, 19, 8, 0)))
        self.assertEqual(decision.intent, "conversation")
        self.assertIn("Rafa", decision.reply)
        self.assertFalse(decision.should_remember)


if __name__ == "__main__":
    unittest.main()
