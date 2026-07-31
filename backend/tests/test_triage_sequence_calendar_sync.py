import tempfile
import unittest
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

_SP = ZoneInfo("America/Sao_Paulo")

from nexus_core.calendar import CalendarIndex
from nexus_core.calendar_sync import CalendarSyncProvider, CalendarSyncService
from nexus_core.conversation import ConversationStore
from nexus_core.graph import IntelligenceGraph
from nexus_core.models import CalendarEvent, Channel, InboundMessage
from nexus_core.pipeline import NexusPipeline, PipelineConfig
from nexus_core.pre_llm import PreLLMProcessor
from nexus_core.proactive import ReminderStore

from _fakes import scripted_brain


class RecordingCalendarProvider(CalendarSyncProvider):
    def __init__(self):
        self.synced = []

    def sync_event(self, event: CalendarEvent, context):
        self.synced.append((event, context))
        return {"provider": "recording-calendar", "external_id": f"recording-{event.id}", "status": "synced"}


class PreLLMSequenceTests(unittest.TestCase):
    def test_pre_llm_processor_exposes_ordered_script_sequence_and_trace(self):
        processor = PreLLMProcessor()
        message = InboundMessage(
            message_id="seq-1",
            channel=Channel.TELEGRAM,
            user_id="user-1",
            text="Preciso revisar proposta do Nexus com Ana ate 2026-06-21",
            received_at=datetime(2026, 6, 18, 16, 0, tzinfo=timezone.utc),
        )
        report = processor.process_batch([message])
        self.assertEqual(
            processor.stage_names(),
            [
                "sanitize_text",
                "filter_noise",
                "deduplicate",
                "normalize_text",
                "classify_information_type",
                "extract_entities",
                "extract_temporal_signals",
                "extract_priority",
                "build_associations",
                "detect_calendar_conflicts",
                "detect_prompt_injection",
                "decide_llm_need",
            ],
        )
        self.assertEqual([stage.name for stage in report.items[0].stage_trace], processor.stage_names())


class CalendarSyncTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_db = f"{self._tmp.name}/atlas.sqlite3"

    def tearDown(self):
        self._tmp.cleanup()

    def _pipeline(self, brain, calendar, provider):
        return NexusPipeline(
            config=PipelineConfig(webhook_secret="dev-secret"),
            graph=IntelligenceGraph(),
            calendar=calendar,
            brain=brain,
            conversation=ConversationStore(self.tmp_db),
            reminders=ReminderStore(self.tmp_db),
            calendar_sync=CalendarSyncService(providers=[provider]),
        )

    def test_confirmed_event_syncs_to_calendar_provider(self):
        provider = RecordingCalendarProvider()
        brain = scripted_brain(
            {
                "reply": "Agendado!",
                "intent": "capture",
                "should_remember": True,
                "events": [{"title": "Reuniao com Ana", "date": "2026-06-20", "time": "15:00", "duration_min": 60}],
            }
        )
        message = InboundMessage(
            message_id="cal-1",
            channel=Channel.TELEGRAM,
            user_id="user-1",
            text="reuniao com ana",
            received_at=datetime(2026, 6, 18, 16, 5, tzinfo=timezone.utc),
            metadata={"reply_chat_id": 1},
        )
        result = self._pipeline(brain, CalendarIndex(), provider).handle_message(message, provided_secret="dev-secret")
        self.assertEqual(result.kind, "event")
        self.assertEqual(len(provider.synced), 1)
        self.assertEqual(provider.synced[0][0].title, "Reuniao com Ana")
        self.assertIn("calendar.synced", [event.event_type for event in result.audit_events])

    def test_conflicting_event_does_not_sync(self):
        provider = RecordingCalendarProvider()
        calendar = CalendarIndex()
        calendar.add(
            CalendarEvent(
                title="call com Ana",
                starts_at=datetime(2026, 6, 20, 15, 0, tzinfo=_SP),
                ends_at=datetime(2026, 6, 20, 16, 0, tzinfo=_SP),
                person="Ana",
            )
        )
        brain = scripted_brain(
            {
                "reply": "Bate horario.",
                "intent": "capture",
                "should_remember": True,
                "events": [{"title": "Reuniao com Bruno", "date": "2026-06-20", "time": "15:30", "duration_min": 30}],
            }
        )
        message = InboundMessage(
            message_id="cal-2",
            channel=Channel.TELEGRAM,
            user_id="user-1",
            text="reuniao com bruno",
            received_at=datetime(2026, 6, 18, 16, 6, tzinfo=timezone.utc),
            metadata={"reply_chat_id": 1},
        )
        result = self._pipeline(brain, calendar, provider).handle_message(message, provided_secret="dev-secret")
        self.assertEqual(result.kind, "conflict")
        self.assertEqual(provider.synced, [])


if __name__ == "__main__":
    unittest.main()
