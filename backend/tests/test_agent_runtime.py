import unittest

from nexus_core.agents import AgentRuntime
from nexus_core.graph import IntelligenceGraph
from nexus_core.models import PipelineResult


def _result(reply: str, kind: str = "conversation") -> PipelineResult:
    return PipelineResult(kind=kind, reply=reply, graph=IntelligenceGraph(), audit_events=[])


class AgentRuntimeTests(unittest.TestCase):
    def test_channel_reply_is_the_brain_reply_verbatim(self):
        result = _result("Boa, Rafa! Agendei a academia às 10:30. Te cutuco antes. 💪", kind="event")
        agent = AgentRuntime().coordinate(result)
        self.assertEqual(agent.channel_reply, "Boa, Rafa! Agendei a academia às 10:30. Te cutuco antes. 💪")
        self.assertEqual(agent.mode, "autonomous_conversational")
        self.assertTrue(agent.typing_indicator)

    def test_channel_reply_scrubs_internal_fragments(self):
        result = _result("Resposta boa <think>raciocínio secreto</think> stage_trace")
        agent = AgentRuntime().coordinate(result)
        self.assertNotIn("<think>", agent.channel_reply)
        self.assertNotIn("stage_trace", agent.channel_reply)
        self.assertNotIn("review_llm_judgement", agent.channel_reply)
        self.assertIn("Resposta boa", agent.channel_reply)


if __name__ == "__main__":
    unittest.main()
