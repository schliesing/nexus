import unittest
from datetime import datetime, timezone

from nexus_core.calendar import CalendarIndex
from nexus_core.models import CalendarEvent, Channel, InboundMessage
from nexus_core.pre_llm import InformationType, PreLLMProcessor


class PreLLMProcessorTests(unittest.TestCase):
    def test_filters_noise_duplicates_and_redacts_secrets_before_llm(self):
        processor = PreLLMProcessor()
        first = InboundMessage(
            message_id="tg-10",
            channel=Channel.TELEGRAM,
            user_id="user-1",
            text="ok",
            received_at=datetime(2026, 6, 18, 13, 0, tzinfo=timezone.utc),
        )
        second = InboundMessage(
            message_id="tg-11",
            channel=Channel.TELEGRAM,
            user_id="user-1",
            text="Minha chave api_key=AIzaSyDUMMY_FAKE_KEY_FOR_TESTS_ONLY_000 para o Nexus",
            received_at=datetime(2026, 6, 18, 13, 1, tzinfo=timezone.utc),
        )
        duplicate = InboundMessage(
            message_id="tg-12",
            channel=Channel.TELEGRAM,
            user_id="user-1",
            text="Minha chave api_key=AIzaSyDUMMY_FAKE_KEY_FOR_TESTS_ONLY_000 para o Nexus",
            received_at=datetime(2026, 6, 18, 13, 2, tzinfo=timezone.utc),
        )

        report = processor.process_batch([first, second, duplicate])

        self.assertEqual(len(report.items), 1)
        self.assertIn("conversation", report.filtered[0].reason)
        self.assertIn("duplicate", report.filtered[1].reason)
        self.assertNotIn("AIzaSyDUMMY_FAKE_KEY_FOR_TESTS_ONLY_000", report.items[0].sanitized_text)
        self.assertTrue(report.items[0].needs_llm)

    def test_filters_greetings_as_conversation_not_memory(self):
        processor = PreLLMProcessor()
        messages = [
            InboundMessage(
                message_id="hello-1",
                channel=Channel.TELEGRAM,
                user_id="user-1",
                text="olá",
                received_at=datetime(2026, 6, 19, 10, 0, tzinfo=timezone.utc),
            ),
            InboundMessage(
                message_id="hello-2",
                channel=Channel.TELEGRAM,
                user_id="user-1",
                text="/start",
                received_at=datetime(2026, 6, 19, 10, 1, tzinfo=timezone.utc),
            ),
        ]

        report = processor.process_batch(messages)

        self.assertEqual(report.items, [])
        self.assertEqual(len(report.filtered), 2)
        self.assertTrue(all("conversation" in item.reason for item in report.filtered))

    def test_classifies_task_reminder_event_and_idea_without_llm_when_confident(self):
        processor = PreLLMProcessor()
        messages = [
            InboundMessage(
                message_id="task-1",
                channel=Channel.TELEGRAM,
                user_id="user-1",
                text="Preciso revisar proposta do Nexus com Ana ate 2026-06-21",
                received_at=datetime(2026, 6, 18, 14, 0, tzinfo=timezone.utc),
            ),
            InboundMessage(
                message_id="reminder-1",
                channel=Channel.TELEGRAM,
                user_id="user-1",
                text="Me lembra amanha as 09:00 de ligar para Ana sobre Nexus",
                received_at=datetime(2026, 6, 18, 14, 1, tzinfo=timezone.utc),
            ),
            InboundMessage(
                message_id="event-1",
                channel=Channel.TELEGRAM,
                user_id="user-1",
                text="Reuniao com Bruno em 2026-06-20 15:00 por 60min sobre Nexus",
                received_at=datetime(2026, 6, 18, 14, 2, tzinfo=timezone.utc),
            ),
            InboundMessage(
                message_id="idea-1",
                channel=Channel.TELEGRAM,
                user_id="user-1",
                text="Ideia: conectar agenda, tarefas e memoria no Nexus",
                received_at=datetime(2026, 6, 18, 14, 3, tzinfo=timezone.utc),
            ),
        ]

        report = processor.process_batch(messages)
        kinds = [item.primary_type for item in report.items]

        self.assertEqual(
            kinds,
            [
                InformationType.TASK,
                InformationType.REMINDER,
                InformationType.EVENT,
                InformationType.IDEA,
            ],
        )
        self.assertTrue(all(not item.needs_llm for item in report.items))
        self.assertEqual(report.items[0].entities["people"], ["Ana"])
        self.assertEqual(report.items[2].entities["people"], ["Bruno"])
        self.assertEqual(report.items[0].entities["projects"], ["Nexus"])

    def test_creates_associations_and_detects_calendar_conflicts(self):
        calendar = CalendarIndex()
        calendar.add(
            CalendarEvent(
                title="call com Ana",
                starts_at=datetime(2026, 6, 20, 15, 0, tzinfo=timezone.utc),
                ends_at=datetime(2026, 6, 20, 16, 0, tzinfo=timezone.utc),
                topic="Nexus",
                person="Ana",
            )
        )
        processor = PreLLMProcessor(calendar=calendar)
        message = InboundMessage(
            message_id="event-2",
            channel=Channel.TELEGRAM,
            user_id="user-1",
            text="Reuniao com Ana em 2026-06-20 15:30 por 30min sobre Nexus",
            received_at=datetime(2026, 6, 18, 14, 5, tzinfo=timezone.utc),
        )

        report = processor.process_batch([message])
        item = report.items[0]

        self.assertEqual(item.primary_type, InformationType.EVENT)
        self.assertEqual(item.conflicts[0].title, "call com Ana")
        self.assertIn(("message:event-2", "mentions_person", "person:Ana"), item.associations)
        self.assertIn(("message:event-2", "relates_to_project", "project:Nexus"), item.associations)
        self.assertIn(("person:Ana", "connected_to_project", "project:Nexus"), item.associations)

    def test_extracts_task_semantics_for_documents_people_and_concepts(self):
        processor = PreLLMProcessor()
        message = InboundMessage(
            message_id="docs-1",
            channel=Channel.TELEGRAM,
            user_id="user-1",
            text=(
                "Amanhã também eu preciso mandar os documentos da inexigibilidade do Marçal "
                "para o comandante e assinar para poder disparar o empenho disso logo."
            ),
            received_at=datetime(2026, 6, 19, 5, 41, tzinfo=timezone.utc),
        )

        item = processor.process_batch([message]).items[0]

        self.assertEqual(item.entities["people"], ["Marçal", "comandante"])
        self.assertEqual(item.entities["documents"], ["documentos da inexigibilidade do Marçal"])
        self.assertEqual(item.entities["concepts"], ["inexigibilidade", "empenho"])
        self.assertIn(
            ("document:documentos da inexigibilidade do Marçal", "about_person", "person:Marçal"),
            item.associations,
        )
        self.assertIn(
            ("document:documentos da inexigibilidade do Marçal", "involves_person", "person:comandante"),
            item.associations,
        )
        self.assertIn(
            ("document:documentos da inexigibilidade do Marçal", "about_concept", "concept:inexigibilidade"),
            item.associations,
        )


if __name__ == "__main__":
    unittest.main()
