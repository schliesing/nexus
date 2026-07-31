"""Brain prompt — datas pré-resolvidas (anti off-by-one) + deferência + memórias relevantes."""

import json
import unittest
from datetime import datetime

from nexus_core.brain.context import BrainContext
from nexus_core.brain.prompt import _date_table, build_system_prompt, build_user_prompt


class DateTableTests(unittest.TestCase):
    def test_relative_dates_are_deterministic(self):
        now = datetime(2026, 6, 23, 9, 0)  # segunda
        table = _date_table(now)
        self.assertTrue(table["hoje"].startswith("2026-06-23"))
        self.assertTrue(table["amanha"].startswith("2026-06-24"))      # NÃO 06-25
        self.assertTrue(table["depois_de_amanha"].startswith("2026-06-25"))
        self.assertEqual(len(table["proximos_7_dias"]), 7)  # amanhã .. +7, sem duplicar hoje
        self.assertTrue(table["proximos_7_dias"][0].startswith("2026-06-24"))  # começa amanhã

    def test_amanha_crosses_month_correctly(self):
        now = datetime(2026, 6, 30, 23, 30)  # fim do mês, à noite
        table = _date_table(now)
        self.assertTrue(table["amanha"].startswith("2026-07-01"))  # vira o mês certo


class UserPromptTests(unittest.TestCase):
    def _ctx(self, **kw):
        base = dict(message_text="oi", now=datetime(2026, 6, 23, 9, 0))
        base.update(kw)
        return BrainContext(**base)

    def test_prompt_includes_calendar(self):
        prompt = build_user_prompt(self._ctx())
        self.assertIn("calendario", prompt)
        self.assertIn("2026-06-24", prompt)  # amanhã resolvido no texto

    def test_prompt_injects_relevant_memories(self):
        ctx = self._ctx(relevant_memories=[
            {"key": "idea:micro-rede", "type": "idea", "label": "micro-rede da igreja",
             "summary": "Rafa lidera a micro-rede", "score": 0.9},
        ])
        prompt = build_user_prompt(ctx)
        self.assertIn("memorias_relevantes", prompt)
        self.assertIn("micro-rede da igreja", prompt)

    def test_system_prompt_has_deference_policy(self):
        system = build_system_prompt()
        self.assertIn("DEFERÊNCIA", system)
        self.assertIn("QUANDO QUESTIONAR", system)


if __name__ == "__main__":
    unittest.main()
