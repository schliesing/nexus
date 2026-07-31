"""RSI Fase 0 — telemetria estruturada (a caixa-preta do Nexus).

Prova que o bug real do Rafa está coberto: o Nexus agora SABE quando falhou
(soluço do cérebro, áudio ruim) e registra o feedback negativo. Inclui o teste
de regressão de redação que o blueprint exigiu (segredo nunca chega ao disco).
"""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timezone

from nexus_core.brain import NexusBrain
from nexus_core.calendar import CalendarIndex
from nexus_core.conversation import ConversationStore
from nexus_core.graph import IntelligenceGraph
from nexus_core.memory_atlas import MemoryAtlasStore
from nexus_core.models import Channel, InboundMessage
from nexus_core.pipeline import NexusPipeline, PipelineConfig, _detect_negative_feedback
from nexus_core.proactive import ReminderStore
from nexus_core.transcription import (
    Segment,
    TranscriptionProvider,
    TranscriptionRequest,
    TranscriptionResult,
    VoiceTranscriptionService,
)
from nexus_core.transcription.providers import _is_low_quality, _logprob_to_confidence

from _fakes import scripted_brain


class FailingChatClient:
    def complete(self, system: str, user: str, *, max_tokens: int = 2000) -> str:
        raise RuntimeError("simulated network outage")


class LowQualitySTTProvider(TranscriptionProvider):
    def transcribe(self, request: TranscriptionRequest) -> TranscriptionResult:
        return TranscriptionResult(
            text="aham eee tã",  # texto não-vazio mas lixo
            language="pt-BR",
            confidence=0.18,
            provider="local-faster-whisper",
            model="large-v3-turbo",
            duration_seconds=3.0,
            segments=[Segment(start_seconds=0.0, end_seconds=3.0, text="aham eee tã", confidence=0.18)],
            metadata={"stt_low_quality": True, "stt_mean_avg_logprob": -1.7, "stt_max_no_speech_prob": 0.71, "stt_chars": 11},
        )


class TelemetryStoreTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db = f"{self._tmp.name}/atlas.sqlite3"
        self.store = MemoryAtlasStore(self.db)

    def tearDown(self):
        self._tmp.cleanup()

    def test_log_and_read_roundtrip(self):
        self.store.log_event(event_type="brain.degraded", component="brain", ok=0, error_type="RuntimeError")
        self.store.log_event(event_type="voice.low_quality", component="stt", ok=0)
        rows = self.store.recent_events(limit=10)
        self.assertEqual(len(rows), 2)
        types = {r["event_type"] for r in rows}
        self.assertEqual(types, {"brain.degraded", "voice.low_quality"})

    def test_daily_rollup_counts(self):
        for _ in range(3):
            self.store.log_event(event_type="brain.degraded", component="brain", ok=0)
        self.store.log_event(event_type="voice.low_quality", component="stt", ok=0)
        day = datetime.now(timezone.utc).date().isoformat()
        rollup = self.store.daily_event_rollup(day)
        self.assertEqual(rollup["brain_degraded"], 3)
        self.assertEqual(rollup["voice_low_quality"], 1)

    def test_secret_is_redacted_in_details(self):
        """REGRESSÃO DE SEGURANÇA: segredo em details nunca chega cru ao disco."""
        self.store.log_event(
            event_type="llm.call", component="transport",
            details={"leak": "AIzaSyFAKEKEY1234567890abcdefghij", "auth": "token=supersecret123"},
        )
        with self.store._connect() as conn:
            raw = conn.execute("SELECT details_json FROM events LIMIT 1").fetchone()[0]
        self.assertNotIn("AIzaSyFAKEKEY1234567890abcdefghij", raw)
        self.assertNotIn("supersecret123", raw)
        self.assertIn("[secret]", raw)

    def test_log_event_never_raises(self):
        # Mesmo com tipo inesperado, não pode derrubar o hot-path.
        try:
            self.store.log_event(event_type="x", component="y", latency_ms="not-a-number")
        except Exception as exc:  # pragma: no cover
            self.fail(f"log_event levantou: {exc}")


class BrainTelemetryTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.store = MemoryAtlasStore(f"{self._tmp.name}/atlas.sqlite3")

    def tearDown(self):
        self._tmp.cleanup()

    def test_brain_degraded_is_recorded_not_silent(self):
        """O 'soluço' do Rafa agora deixa rastro."""
        from nexus_core.brain.context import BrainContext

        brain = NexusBrain(client=FailingChatClient(), telemetry=self.store)
        ctx = BrainContext(message_text="oi", now=datetime.now(timezone.utc), history=[])
        decision = brain.think(ctx)
        self.assertIn("soluço", decision.reply)  # ainda responde quente
        rows = self.store.recent_events(event_types=["brain.degraded"])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["error_type"], "RuntimeError")
        self.assertEqual(rows[0]["ok"], 0)


class PipelineTelemetryTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db = f"{self._tmp.name}/atlas.sqlite3"
        self.store = MemoryAtlasStore(self.db)

    def tearDown(self):
        self._tmp.cleanup()

    def _pipeline(self, transcription, brain):
        return NexusPipeline(
            config=PipelineConfig(webhook_secret="dev-secret"),
            graph=IntelligenceGraph(),
            calendar=CalendarIndex(),
            transcription=transcription,
            brain=brain,
            conversation=ConversationStore(self.db),
            reminders=ReminderStore(self.db),
            memory_atlas=self.store,
        )

    def test_low_quality_audio_goes_to_brain_flagged_uncertain(self):
        # Fase 6: áudio de baixa qualidade (texto não-vazio) NÃO é mais barrado — vai pro cérebro
        # com `audio_incerto`=true, pra ele inferir o provável ou perguntar a palavra duvidosa.
        captured: dict[str, str] = {}

        def capture(user_prompt):
            captured["user"] = user_prompt
            return {"reply": "É 'frango assado' que você falou?", "intent": "question"}

        pipeline = self._pipeline(
            VoiceTranscriptionService(provider=LowQualitySTTProvider()),
            scripted_brain(capture),
        )
        message = InboundMessage(
            message_id="voice-lq", channel=Channel.TELEGRAM, user_id="rafa",
            text="", audio_url="/tmp/lq.ogg",
            received_at=datetime(2026, 6, 22, 15, 0, tzinfo=timezone.utc),
            metadata={"reply_chat_id": 1},
        )
        result = pipeline.handle_message(message, provided_secret="dev-secret")
        # O cérebro foi acionado e recebeu o aviso de incerteza.
        self.assertIn('"audio_incerto": true', captured["user"])
        # Não devolveu mais o "não consegui entender" seco.
        self.assertNotIn("não consegui entender", result.reply)
        # E o evento de baixa qualidade continua registrado.
        rows = self.store.recent_events(event_types=["voice.low_quality"])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["ok"], 0)

    def test_negative_feedback_is_recorded(self):
        pipeline = self._pipeline(
            VoiceTranscriptionService(),
            scripted_brain({"reply": "ok"}),
        )
        message = InboundMessage(
            message_id="fb-1", channel=Channel.TELEGRAM, user_id="rafa",
            text="cara você não entendeu nada do que eu falei",
            received_at=datetime(2026, 6, 22, 15, 1, tzinfo=timezone.utc),
            metadata={"reply_chat_id": 1},
        )
        pipeline.handle_message(message, provided_secret="dev-secret")
        rows = self.store.recent_events(event_types=["user.negative_feedback"])
        self.assertEqual(len(rows), 1)


class HelperTests(unittest.TestCase):
    def test_logprob_to_confidence(self):
        self.assertIsNone(_logprob_to_confidence(None))
        self.assertGreater(_logprob_to_confidence(-0.2), 0.7)
        self.assertLess(_logprob_to_confidence(-1.5), 0.3)

    def test_is_low_quality(self):
        self.assertTrue(_is_low_quality("", None, None))            # vazio
        self.assertTrue(_is_low_quality("oi", -1.8, None))           # logprob ruim
        self.assertTrue(_is_low_quality("oi", -0.3, 0.8))            # no_speech alto
        self.assertFalse(_is_low_quality("tudo certo aqui", -0.3, 0.1))

    def test_detect_negative_feedback(self):
        for good in ["você não entendeu", "tá errado isso", "não era isso", "manda de novo", "tá com problema"]:
            self.assertTrue(_detect_negative_feedback(good), good)
        for neutral in ["valeu, perfeito", "anota aí reunião amanhã", "bom dia"]:
            self.assertFalse(_detect_negative_feedback(neutral), neutral)


if __name__ == "__main__":
    unittest.main()
