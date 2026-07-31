import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from nexus_core.calendar import CalendarIndex
from nexus_core.conversation import ConversationStore
from nexus_core.graph import IntelligenceGraph
from nexus_core.memory_atlas import MemoryAtlasStore
from nexus_core.models import Channel, InboundMessage, PipelineResult
from nexus_core.pipeline import NexusPipeline, PipelineConfig
from nexus_core.proactive import ReminderStore

from _fakes import scripted_brain


def _pipeline(brain, tmp_db):
    return NexusPipeline(
        config=PipelineConfig(webhook_secret="dev-secret"),
        graph=IntelligenceGraph(),
        calendar=CalendarIndex(),
        brain=brain,
        conversation=ConversationStore(tmp_db),
        reminders=ReminderStore(tmp_db),
    )


def _msg(message_id, text):
    return InboundMessage(
        message_id=message_id,
        channel=Channel.TELEGRAM,
        user_id="user-1",
        text=text,
        received_at=datetime(2026, 6, 19, 12, 0, tzinfo=timezone.utc),
        metadata={"reply_chat_id": 1},
    )


class MemoryAtlasTests(unittest.TestCase):
    def test_records_pipeline_result_as_queryable_graph_payload(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db = str(Path(temp_dir) / "atlas.sqlite3")
            store = MemoryAtlasStore(db)
            brain = scripted_brain(
                {
                    "reply": "Guardei essa ideia.",
                    "intent": "capture",
                    "should_remember": True,
                    "memories": [{"type": "idea", "label": "Mapa 3D de memórias", "summary": "visualizar o grafo"}],
                    "graph_links": [{"source": "idea:Mapa 3D", "relation": "relates_to", "target": "project:Nexus"}],
                }
            )
            message = _msg("tg-atlas-1", "ideia: mapa 3D das memórias do Nexus")
            result = _pipeline(brain, db).handle_message(message, provided_secret="dev-secret")
            store.record_pipeline_result(message, result)
            payload = store.graph_payload()

            self.assertGreaterEqual(payload["counts"]["nodes"], 2)
            self.assertEqual(payload["counts"]["memories"], 1)
            self.assertIn("memory:telegram:tg-atlas-1", {node["id"] for node in payload["nodes"]})
            self.assertEqual(payload["memories"][0]["source"], "telegram")

    def test_captured_target_node_is_hidden_behind_memory(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db = str(Path(temp_dir) / "atlas.sqlite3")
            store = MemoryAtlasStore(db)
            brain = scripted_brain(
                {
                    "reply": "Anotei a tarefa.",
                    "intent": "capture",
                    "should_remember": True,
                    "tasks": [{"title": "Enviar documentos ao comandante"}],
                }
            )
            message = _msg("tg-docs-atlas", "preciso enviar os documentos ao comandante")
            result = _pipeline(brain, db).handle_message(message, provided_secret="dev-secret")
            store.record_pipeline_result(message, result)
            payload = store.graph_payload()
            task_nodes = [node for node in payload["nodes"] if node["type"] == "task"]
            # O no task capturado fica escondido atras do no de memoria.
            self.assertEqual([node["id"] for node in task_nodes], ["memory:telegram:tg-docs-atlas"])

    def test_graph_payload_hides_technical_message_nodes(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            store = MemoryAtlasStore(str(Path(temp_dir) / "atlas.sqlite3"))
            graph = IntelligenceGraph()
            graph.add_node("message", "telegram:990001:990001", "telegram:990001:990001")
            graph.add_node("project", "Nexus", "Nexus")
            graph.add_edge("message", "telegram:990001:990001", "relates_to_project", "project", "Nexus")
            message = _msg("telegram:990001:990001", "ideia: visualizar memorias do Nexus")
            store.record_pipeline_result(
                message,
                PipelineResult(kind="idea", reply="Registrado.", graph=graph, audit_events=[]),
            )
            payload = store.graph_payload()
            self.assertNotIn("message", {node["type"] for node in payload["nodes"]})
            for edge in payload["edges"]:
                self.assertFalse(edge["source"].startswith("message:"))
                self.assertFalse(edge["target"].startswith("message:"))


if __name__ == "__main__":
    unittest.main()
