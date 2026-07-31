import unittest
from datetime import datetime, timezone

from nexus_core.calendar import CalendarIndex
from nexus_core.graph import IntelligenceGraph
from nexus_core.models import Channel, InboundMessage
from nexus_core.pipeline import NexusPipeline, PipelineConfig
from nexus_core.security import redact_text, validate_webhook_secret

from _fakes import scripted_brain


def _msg(text: str, message_id: str = "tg-x", user_id: str = "user-1") -> InboundMessage:
    return InboundMessage(
        message_id=message_id,
        channel=Channel.TELEGRAM,
        user_id=user_id,
        text=text,
        received_at=datetime(2026, 6, 19, 12, 0, tzinfo=timezone.utc),
        metadata={"reply_chat_id": 123},
    )


def _pipeline(brain, tmp_db) -> NexusPipeline:
    from nexus_core.conversation import ConversationStore
    from nexus_core.proactive import ReminderStore

    return NexusPipeline(
        config=PipelineConfig(webhook_secret="dev-secret"),
        graph=IntelligenceGraph(),
        calendar=CalendarIndex(),
        brain=brain,
        conversation=ConversationStore(tmp_db),
        reminders=ReminderStore(tmp_db),
    )


class SecurityTests(unittest.TestCase):
    def test_redacts_common_pii_and_api_keys(self):
        text = (
            "email rafael@example.com telefone +55 11 99999-8888 "
            "api_key=AIzaSyDUMMY_FAKE_KEY_FOR_TESTS_ONLY_000"
        )
        redacted = redact_text(text)
        self.assertNotIn("rafael@example.com", redacted)
        self.assertNotIn("+55 11 99999-8888", redacted)
        self.assertNotIn("AIzaSyDUMMY_FAKE_KEY_FOR_TESTS_ONLY_000", redacted)
        self.assertIn("[email]", redacted)
        self.assertIn("[phone]", redacted)
        self.assertIn("[secret]", redacted)

    def test_webhook_secret_must_match_expected_secret(self):
        self.assertTrue(validate_webhook_secret("dev-secret", "dev-secret"))
        self.assertFalse(validate_webhook_secret("wrong", "dev-secret"))

    def test_redaction_preserves_iso_dates_for_observability(self):
        redacted = redact_text("entregar ate 2026-06-21 e ligar para +55 11 99999-8888")
        self.assertIn("2026-06-21", redacted)
        self.assertNotIn("+55 11 99999-8888", redacted)


class BrainPipelineTests(unittest.TestCase):
    """The brain is in command: it decides type, reply, graph links and reminders."""

    def setUp(self):
        import tempfile

        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_db = f"{self._tmp.name}/atlas.sqlite3"

    def tearDown(self):
        self._tmp.cleanup()

    def test_brain_reply_is_propagated_verbatim_to_user(self):
        brain = scripted_brain({"reply": "Boa, Rafa! Anotei.", "intent": "capture", "should_remember": True})
        result = _pipeline(brain, self.tmp_db).handle_message(_msg("qualquer coisa"), provided_secret="dev-secret")
        self.assertEqual(result.reply, "Boa, Rafa! Anotei.")
        self.assertEqual(result.audit_events[-1].event_type, "pipeline.completed")

    def test_task_with_graph_links_creates_neural_connections(self):
        brain = scripted_brain(
            {
                "reply": "Fechou.",
                "intent": "capture",
                "should_remember": True,
                "tasks": [{"title": "Revisar proposta Nexus com Ana", "due_date": "2026-06-21"}],
                "graph_links": [
                    {"source": "project:Nexus", "relation": "involves", "target": "person:Ana"},
                ],
            }
        )
        result = _pipeline(brain, self.tmp_db).handle_message(_msg("revisar proposta"), provided_secret="dev-secret")
        self.assertEqual(result.kind, "task")
        self.assertEqual(result.task.title, "Revisar proposta Nexus com Ana")
        self.assertEqual(result.task.due_date, "2026-06-21")
        # conexao neural entre conceitos/pessoas/projetos é criada pelo cérebro,
        # com keys NORMALIZADAS (slug) para não duplicar por maiúscula/acento
        self.assertTrue(result.graph.has_node("project", "nexus"))
        self.assertTrue(result.graph.has_node("person", "ana"))
        self.assertTrue(result.graph.has_edge("project", "nexus", "involves", "person", "ana"))
        # a task nasce com chave canônica (assunto+data), não placeholder do link
        self.assertTrue(result.graph.has_node("task", "revisar-proposta-nexus-com-ana|2026-06-21"))

    def test_event_conflict_is_protected(self):
        brain = scripted_brain(
            [
                {
                    "reply": "Agendei.",
                    "intent": "capture",
                    "should_remember": True,
                    "events": [{"title": "call com Ana", "date": "2026-06-20", "time": "15:00", "duration_min": 60}],
                },
                {
                    "reply": "Opa, bate horario.",
                    "intent": "capture",
                    "should_remember": True,
                    "events": [{"title": "revisao com Bruno", "date": "2026-06-20", "time": "15:30", "duration_min": 30}],
                },
            ]
        )
        pipeline = _pipeline(brain, self.tmp_db)
        first = pipeline.handle_message(_msg("call ana", message_id="ev-1"), provided_secret="dev-secret")
        second = pipeline.handle_message(_msg("call bruno", message_id="ev-2"), provided_secret="dev-secret")
        self.assertEqual(first.kind, "event")
        self.assertEqual(second.kind, "conflict")
        self.assertTrue(second.conflicts)

    def test_reminder_is_scheduled(self):
        brain = scripted_brain(
            {
                "reply": "Te cutuco antes.",
                "intent": "capture",
                "should_remember": True,
                "reminders": [{"label": "academia", "due_at": "2026-06-19T10:30", "lead_minutes": [60, 30, 15]}],
            }
        )
        result = _pipeline(brain, self.tmp_db).handle_message(_msg("academia 10:30"), provided_secret="dev-secret")
        self.assertTrue(result.scheduled_reminders)

    def test_smalltalk_does_not_pollute_graph(self):
        brain = scripted_brain({"reply": "Bom dia, Rafa!", "intent": "smalltalk", "should_remember": False})
        result = _pipeline(brain, self.tmp_db).handle_message(_msg("bom dia"), provided_secret="dev-secret")
        self.assertEqual(result.kind, "conversation")
        self.assertEqual(len(result.graph.nodes), 0)

    def test_rejects_invalid_webhook_secret(self):
        brain = scripted_brain({"reply": "x"})
        with self.assertRaises(PermissionError):
            _pipeline(brain, self.tmp_db).handle_message(_msg("oi"), provided_secret="wrong")

    def test_conversation_memory_records_both_sides(self):
        from nexus_core.conversation import ConversationStore

        brain = scripted_brain({"reply": "Anotado!", "intent": "capture"})
        pipeline = _pipeline(brain, self.tmp_db)
        pipeline.handle_message(_msg("lembra disso"), provided_secret="dev-secret")
        turns = ConversationStore(self.tmp_db).recent("user-1")
        self.assertGreaterEqual(len(turns), 2)
        self.assertEqual(turns[-1].role, "nexus")
        self.assertEqual(turns[-1].text, "Anotado!")


class BrainEditOpsTests(unittest.TestCase):
    """Edição via SQLite (fonte única, como em produção): corrigir, concluir, mesclar."""

    def setUp(self):
        import tempfile

        from nexus_core.memory_atlas import MemoryAtlasStore

        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_db = f"{self._tmp.name}/atlas.sqlite3"
        self.store = MemoryAtlasStore(self.tmp_db)

    def tearDown(self):
        self._tmp.cleanup()

    def _pipeline(self, brain):
        from nexus_core.conversation import ConversationStore
        from nexus_core.proactive import ReminderStore

        return NexusPipeline(
            config=PipelineConfig(webhook_secret="dev-secret"),
            graph=IntelligenceGraph(),
            calendar=CalendarIndex(),
            brain=brain,
            conversation=ConversationStore(self.tmp_db),
            reminders=ReminderStore(self.tmp_db),
            memory_atlas=self.store,
        )

    def _process(self, pipeline, msg):
        r = pipeline.handle_message(msg, provided_secret="dev-secret")
        if r.kind not in {"conversation", "filtered"}:
            self.store.record_pipeline_result(msg, r)
        m = r.graph_mutations or {}
        if any(m.get(k) for k in ("completed", "deleted", "merges")):
            self.store.apply_mutations(m.get("completed"), m.get("deleted"), m.get("merges"))
        return r

    def _events(self):
        return [it for it in self.store.editable_items() if it["type"] == "event"]

    def test_rementioning_same_subject_updates_instead_of_duplicating(self):
        pipeline = self._pipeline(
            scripted_brain(
                [
                    {"reply": "ok", "intent": "capture", "should_remember": True,
                     "events": [{"title": "Jogo do Brasil", "date": "2026-06-19", "time": "07:30"}]},
                    {"reply": "corrigi", "intent": "capture", "should_remember": True,
                     "events": [{"title": "Jogo do Brasil", "date": "2026-06-19", "time": "19:30",
                                 "key": "event:jogo-do-brasil|2026-06-19"}]},
                ]
            )
        )
        self._process(pipeline, _msg("jogo 7h30", message_id="m1"))
        self._process(pipeline, _msg("é 19h30", message_id="m2"))
        events = self._events()
        self.assertEqual(len(events), 1)  # atualizou, não duplicou
        self.assertIn("19:30", events[0]["when"])

    def test_completion_marks_status_done(self):
        pipeline = self._pipeline(
            scripted_brain(
                [
                    {"reply": "ok", "intent": "capture", "should_remember": True,
                     "tasks": [{"title": "Treinar", "due_date": "2026-06-19"}]},
                    {"reply": "feito", "intent": "command", "complete": ["task:treinar|2026-06-19"]},
                ]
            )
        )
        self._process(pipeline, _msg("treinar hoje", message_id="m1"))
        self._process(pipeline, _msg("já treinei", message_id="m2"))
        tasks = [it for it in self.store.editable_items() if it["type"] == "task"]
        done = [t for t in tasks if t["status"] == "done"]
        self.assertEqual(len(done), 1)
        self.assertEqual(done[0]["key"], "task:treinar|2026-06-19")

    def test_conflict_detected_from_persisted_atlas_events(self):
        pipeline = self._pipeline(
            scripted_brain(
                [
                    {"reply": "a", "intent": "capture", "should_remember": True,
                     "events": [{"title": "Call A", "date": "2026-06-25", "time": "10:00", "duration_min": 60}]},
                    {"reply": "b", "intent": "capture", "should_remember": True,
                     "events": [{"title": "Call B", "date": "2026-06-25", "time": "10:30", "duration_min": 60}]},
                ]
            )
        )
        self._process(pipeline, _msg("call a", message_id="m1"))
        r2 = self._process(pipeline, _msg("call b", message_id="m2"))
        self.assertEqual(r2.kind, "conflict")  # detectou choque contra o evento salvo no Atlas
        self.assertEqual(len(self._events()), 1)  # B não foi agendado

    def test_merge_consolidates_duplicates(self):
        pipeline = self._pipeline(
            scripted_brain(
                [
                    {"reply": "a", "intent": "capture", "should_remember": True,
                     "events": [{"title": "Jogo A", "date": "2026-06-20", "time": "10:00"}]},
                    {"reply": "b", "intent": "capture", "should_remember": True,
                     "events": [{"title": "Jogo B", "date": "2026-06-20", "time": "14:00"}]},
                    {"reply": "mesmo jogo", "intent": "command",
                     "merge": [{"from_key": "event:jogo-a|2026-06-20", "into_key": "event:jogo-b|2026-06-20"}]},
                ]
            )
        )
        self._process(pipeline, _msg("jogo a", message_id="m1"))
        self._process(pipeline, _msg("jogo b", message_id="m2"))
        self.assertEqual(len(self._events()), 2)
        self._process(pipeline, _msg("são o mesmo", message_id="m3"))
        keys = {e["key"] for e in self._events()}
        self.assertNotIn("event:jogo-a|2026-06-20", keys)
        self.assertIn("event:jogo-b|2026-06-20", keys)


if __name__ == "__main__":
    unittest.main()
