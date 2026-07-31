"""RSI — boletim diário de auto-avaliação (telemetria → texto pro Telegram)."""

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from nexus_core.memory_atlas import MemoryAtlasStore
from nexus_core.rsi.report import build_daily_report


class DailyReportTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.store = MemoryAtlasStore(Path(self._tmp.name) / "atlas.sqlite3")
        self.now = datetime.now(timezone.utc)

    def tearDown(self):
        self._tmp.cleanup()

    def test_calm_day(self):
        report = build_daily_report(self.store, self.now)
        self.assertIn("Dia calmo", report)

    def test_counts_conversations_and_recoveries(self):
        for _ in range(5):
            self.store.log_event(event_type="llm.call", component="transport", ok=1)
        self.store.log_event(event_type="brain.reflexion_recovered", component="brain", ok=1)
        report = build_daily_report(self.store, self.now)
        self.assertIn("processei: 5", report)
        self.assertIn("Me recuperei sozinho", report)

    def test_reports_problems(self):
        self.store.log_event(event_type="llm.call", component="transport", ok=1)
        for _ in range(2):
            self.store.log_event(event_type="voice.low_quality", component="pipeline", ok=0)
        report = build_daily_report(self.store, self.now)
        self.assertIn("Áudio que não entendi", report)
        self.assertNotIn("rodei redondo", report)

    def test_clean_run_when_only_calls(self):
        self.store.log_event(event_type="llm.call", component="transport", ok=1)
        report = build_daily_report(self.store, self.now)
        self.assertIn("rodei redondo", report)

    def test_includes_self_observations(self):
        self.store.log_event(event_type="llm.call", component="transport", ok=1)
        self.store.add_self_observation(kind="reflexion", observation="revisar limiar de STT", confidence=0.3)
        report = build_daily_report(self.store, self.now)
        self.assertIn("Aprendi", report)
        self.assertIn("revisar limiar de STT", report)


if __name__ == "__main__":
    unittest.main()
