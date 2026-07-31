import tempfile
import unittest
from datetime import datetime, timezone

from nexus_core.calendar import CalendarIndex
from nexus_core.conversation import ConversationStore
from nexus_core.graph import IntelligenceGraph
from nexus_core.models import Channel, InboundMessage
from nexus_core.pipeline import NexusPipeline, PipelineConfig
from nexus_core.proactive import ReminderStore
from nexus_core.transcription import (
    Segment,
    TranscriptionProvider,
    TranscriptionRequest,
    TranscriptionResult,
    VoiceTranscriptionService,
)

from _fakes import scripted_brain


class FakePortugueseSTTProvider(TranscriptionProvider):
    def transcribe(self, request: TranscriptionRequest) -> TranscriptionResult:
        return TranscriptionResult(
            text="Preciso revisar proposta do Nexus com Ana ate 2026-06-21",
            language="pt-BR",
            confidence=0.94,
            provider="fake-local-whisper",
            model="whisper-large-v3-turbo",
            duration_seconds=7.4,
            segments=[
                Segment(start_seconds=0.0, end_seconds=7.4, text="...", confidence=0.94)
            ],
            context_hints=["telegram_voice_note", "pt-BR"],
        )


class FakeNoSpeechSTTProvider(TranscriptionProvider):
    def transcribe(self, request: TranscriptionRequest) -> TranscriptionResult:
        return TranscriptionResult(
            text="",
            language="pt-BR",
            confidence=0.0,
            provider="local-whisper-python+silero-vad",
            model="large-v3-turbo",
            duration_seconds=0.0,
            segments=[],
            context_hints=request.context_hints,
            metadata={"vad_skip_reason": "no_speech_detected", "vad_enabled": True},
        )


class VoicePipelineTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_db = f"{self._tmp.name}/atlas.sqlite3"

    def tearDown(self):
        self._tmp.cleanup()

    def _pipeline(self, transcription, brain):
        return NexusPipeline(
            config=PipelineConfig(webhook_secret="dev-secret"),
            graph=IntelligenceGraph(),
            calendar=CalendarIndex(),
            transcription=transcription,
            brain=brain,
            conversation=ConversationStore(self.tmp_db),
            reminders=ReminderStore(self.tmp_db),
        )

    def test_voice_message_is_transcribed_then_handled_by_brain(self):
        brain = scripted_brain(
            {
                "reply": "Anotei a revisão da proposta com a Ana.",
                "intent": "capture",
                "should_remember": True,
                "tasks": [{"title": "Revisar proposta do Nexus com Ana", "due_date": "2026-06-21"}],
            }
        )
        pipeline = self._pipeline(VoiceTranscriptionService(provider=FakePortugueseSTTProvider()), brain)
        message = InboundMessage(
            message_id="voice-1",
            channel=Channel.TELEGRAM,
            user_id="user-1",
            text="",
            audio_url="/tmp/telegram-voice-note.ogg",
            received_at=datetime(2026, 6, 18, 15, 0, tzinfo=timezone.utc),
            metadata={"reply_chat_id": 1},
        )
        result = pipeline.handle_message(message, provided_secret="dev-secret")
        self.assertEqual(result.kind, "task")
        self.assertEqual(result.task.title, "Revisar proposta do Nexus com Ana")
        self.assertEqual(result.transcription.language, "pt-BR")
        self.assertIn("voice.transcribed", [event.event_type for event in result.audit_events])

    def test_voice_without_speech_returns_warm_conversation_reply(self):
        pipeline = self._pipeline(
            VoiceTranscriptionService(provider=FakeNoSpeechSTTProvider()),
            scripted_brain({"reply": "unused"}),
        )
        message = InboundMessage(
            message_id="voice-empty",
            channel=Channel.TELEGRAM,
            user_id="user-1",
            text="",
            audio_url="/tmp/telegram-empty.ogg",
            received_at=datetime(2026, 6, 18, 15, 0, tzinfo=timezone.utc),
            metadata={"reply_chat_id": 1},
        )
        result = pipeline.handle_message(message, provided_secret="dev-secret")
        self.assertEqual(result.kind, "conversation")
        self.assertIn("não consegui entender esse áudio direito", result.reply)
        self.assertEqual(result.transcription.metadata["vad_skip_reason"], "no_speech_detected")


if __name__ == "__main__":
    unittest.main()
