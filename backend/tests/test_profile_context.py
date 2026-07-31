"""Fase 2/3: ficha central do Rafa + lógica contextual (estado do dia).

A ficha (profile) é aplicada DEPOIS do record_pipeline_result (em main._handle_message), pra o
_upsert_node do person:rafael não sobrescrever os campos. Estes testes replicam esse fluxo real
com `_run_like_main` e incluem a regressão do bug "ficha some após record".
"""
from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timezone

from nexus_core.calendar import CalendarIndex
from nexus_core.conversation import ConversationStore
from nexus_core.graph import IntelligenceGraph
from nexus_core.memory_atlas import MemoryAtlasStore
from nexus_core.models import Channel, InboundMessage
from nexus_core.pipeline import NexusPipeline, PipelineConfig
from nexus_core.proactive import ReminderStore

from _fakes import scripted_brain


class ProfileAndContextTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_db = f"{self._tmp.name}/atlas.sqlite3"
        self.atlas = MemoryAtlasStore(db_path=self.tmp_db)
        self._seq = 0

    def tearDown(self):
        self._tmp.cleanup()

    def _pipeline(self, brain):
        return NexusPipeline(
            config=PipelineConfig(webhook_secret="dev-secret"),
            graph=IntelligenceGraph(),
            calendar=CalendarIndex(),
            brain=brain,
            conversation=ConversationStore(self.tmp_db),
            reminders=ReminderStore(self.tmp_db),
            memory_atlas=self.atlas,
        )

    def _msg(self, text):
        self._seq += 1
        return InboundMessage(
            message_id=f"m{self._seq}", channel=Channel.TELEGRAM, user_id="user-1", text=text,
            received_at=datetime(2026, 6, 23, 13, 0, tzinfo=timezone.utc),
            metadata={"reply_chat_id": 1},
        )

    def _run_like_main(self, pipeline, msg):
        """Replica main._handle_message: pipeline -> record -> mutations -> ficha por ÚLTIMO."""
        result = pipeline.handle_message(msg, provided_secret="dev-secret")
        if result.kind not in {"conversation", "filtered"}:
            self.atlas.record_pipeline_result(msg, result)
        muts = result.graph_mutations or {}
        if any(muts.get(k) for k in ("completed", "deleted", "merges")):
            self.atlas.apply_mutations(completed=muts.get("completed"), deleted=muts.get("deleted"), merges=muts.get("merges"))
        decision = getattr(result, "decision", None)
        if decision is not None and getattr(decision, "profile", None):
            self.atlas.update_self_profile(decision.profile)
        return result

    def test_profile_persists_from_decision(self):
        brain = scripted_brain({
            "reply": "Fechou.", "intent": "conversation",
            "profile": {"spouse": "Tati", "workplace": "Quartel", "occupation": "Militar"},
        })
        self._run_like_main(self._pipeline(brain), self._msg("sou militar no quartel, casado com a Tati"))
        self.assertEqual(
            self.atlas.get_self_profile(),
            {"spouse": "Tati", "workplace": "Quartel", "occupation": "Militar"},
        )

    def test_profile_survives_record_pipeline_result(self):
        # Regressão: a msg cria um nó (record toca person:rafael) E traz profile. A ficha,
        # aplicada por último, NÃO pode ser apagada pelo _upsert_node do person:rafael.
        brain = scripted_brain({
            "reply": "Anotado.", "intent": "capture", "should_remember": True,
            "tasks": [{"title": "Comprar pão", "due_date": "2026-06-24"}],
            "profile": {"spouse": "Tati"},
        })
        self._run_like_main(self._pipeline(brain), self._msg("comprar pão amanhã; minha esposa Tati"))
        self.assertEqual(self.atlas.get_self_profile(), {"spouse": "Tati"})

    def test_existing_profile_reaches_the_brain_context(self):
        self.atlas.update_self_profile({"spouse": "Tati"})
        captured = {}

        def capture(user_prompt):
            captured["user"] = user_prompt
            return {"reply": "ok", "intent": "conversation"}

        self._pipeline(scripted_brain(capture)).handle_message(self._msg("oi"), provided_secret="dev-secret")
        self.assertIn("ficha_do_rafa", captured["user"])
        self.assertIn("Tati", captured["user"])

    def test_day_status_round_trips_into_next_context(self):
        # day_status vai pra settings (no pipeline), independente do record.
        self._pipeline(scripted_brain({
            "reply": "Anotado.", "intent": "conversation", "day_status": "trabalhando de casa",
        })).handle_message(self._msg("hoje tô de casa"), provided_secret="dev-secret")

        captured = {}

        def capture(user_prompt):
            captured["user"] = user_prompt
            return {"reply": "ok", "intent": "conversation"}

        self._pipeline(scripted_brain(capture)).handle_message(self._msg("e aí"), provided_secret="dev-secret")
        self.assertIn("trabalhando de casa", captured["user"])


if __name__ == "__main__":
    unittest.main()
