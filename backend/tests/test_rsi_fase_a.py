"""RSI Fase A — reflexion, self_discover, sleep_time, config + wiring no cérebro.

Tudo OFF por padrão; estes testes ligam as flags explicitamente via env.
"""

import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from nexus_core.brain import BrainContext, NexusBrain
from nexus_core.memory_atlas import MemoryAtlasStore
from nexus_core.rsi import config, reflexion, self_discover
from nexus_core.rsi.reflexion import _parse_observations, reactive_retry_hint, should_pause_proactive
from nexus_core.proactive.sleep_time import maybe_sleep_time


class RecordingClient:
    """Cliente que grava cada chamada e devolve respostas em sequência."""

    def __init__(self, replies, raises=False):
        self.replies = [r if isinstance(r, str) else json.dumps(r) for r in replies]
        self.raises = raises
        self.calls = []

    def complete(self, system, user, *, max_tokens=2000):
        self.calls.append({"system": system, "user": user})
        if self.raises:
            raise RuntimeError("LLM fora do ar")
        return self.replies[min(len(self.calls) - 1, len(self.replies) - 1)]


def _ctx(text):
    return BrainContext(message_text=text, now=datetime(2026, 6, 23, 12, 0))


_GOOD = {"reply": "recuperado", "intent": "capture", "should_remember": False, "confidence": 0.7}


# --------------------------- config ---------------------------

class ConfigFlagsTests(unittest.TestCase):
    def tearDown(self):
        for k in ("NEXUS_REFLEXION_ENABLED", "NEXUS_SELF_DISCOVER_ENABLED", "NEXUS_SLEEPTIME_ENABLED", "NEXUS_SLEEPTIME_HOUR"):
            os.environ.pop(k, None)

    def test_all_risky_flags_off_by_default(self):
        self.assertFalse(config.reflexion_enabled())
        self.assertFalse(config.self_discover_enabled())
        self.assertFalse(config.sleeptime_enabled())

    def test_flags_toggle_via_env(self):
        os.environ["NEXUS_REFLEXION_ENABLED"] = "true"
        os.environ["NEXUS_SLEEPTIME_HOUR"] = "5"
        self.assertTrue(config.reflexion_enabled())
        self.assertEqual(config.sleeptime_hour(), 5)

    def test_sleeptime_hour_default(self):
        self.assertEqual(config.sleeptime_hour(), 3)


# --------------------------- reflexion ---------------------------

class ReflexionTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.store = MemoryAtlasStore(Path(self._tmp.name) / "atlas.sqlite3")

    def tearDown(self):
        self._tmp.cleanup()

    def test_parse_observations(self):
        self.assertEqual(_parse_observations("NADA", 3), [])
        self.assertEqual(_parse_observations("", 3), [])
        out = _parse_observations("- áudio ruim\n2. fallback demais\n* parse quebrado", 2)
        self.assertEqual(out, ["áudio ruim", "fallback demais"])  # bullets/numeração removidos, cap 2

    def test_parse_observations_drops_punctuation_only(self):
        # Linhas que sobram só com pontuação/emoji após limpar bullets não viram observação.
        out = _parse_observations("- .\n• !!!\n- áudio ruim", 3)
        self.assertEqual(out, ["áudio ruim"])

    def test_should_pause_proactive_trips_above_threshold(self):
        for _ in range(6):
            self.store.log_event(event_type="brain.degraded", component="brain")
        self.assertTrue(should_pause_proactive(self.store, datetime.now(timezone.utc)))

    def test_should_pause_proactive_calm(self):
        for _ in range(3):
            self.store.log_event(event_type="brain.degraded", component="brain")
        self.assertFalse(should_pause_proactive(self.store, datetime.now(timezone.utc)))

    def test_reflect_on_recent_writes_observations(self):
        for _ in range(3):
            self.store.log_event(event_type="voice.low_quality", component="pipeline", ok=0)
        client = RecordingClient(["áudios chegando ruins\nrever limiar de STT"])
        result = reflexion.reflect_on_recent(self.store, client=client)
        self.assertEqual(result["observations"], 2)
        obs = self.store.recent_self_observations()
        self.assertEqual(len(obs), 2)
        self.assertEqual(obs[0]["corroborated"], 0)  # nasce não-corroborada
        self.assertLessEqual(obs[0]["confidence"], 0.5)

    def test_reflect_on_recent_no_failures_skips(self):
        result = reflexion.reflect_on_recent(self.store, client=RecordingClient(["x"]))
        self.assertEqual(result["observations"], 0)

    def test_reflect_only_counts_reach_client(self):
        self.store.log_event(event_type="brain.degraded", component="brain", ok=0)
        client = RecordingClient(["obs"])
        reflexion.reflect_on_recent(self.store, client=client)
        sent = client.calls[0]["user"]
        self.assertIn("falhas_por_tipo", sent)
        self.assertIn("brain.degraded", sent)

    def test_reflect_handles_client_error(self):
        self.store.log_event(event_type="brain.degraded", component="brain", ok=0)
        result = reflexion.reflect_on_recent(self.store, client=RecordingClient([], raises=True))
        self.assertEqual(result["observations"], 0)
        self.assertIn("error", result)


# --------------------------- self_discover ---------------------------

class SelfDiscoverTests(unittest.TestCase):
    def test_smalltalk_detected(self):
        self.assertTrue(self_discover.looks_smalltalk("oi"))
        self.assertTrue(self_discover.looks_smalltalk("bom dia!"))
        self.assertTrue(self_discover.looks_smalltalk("qualquer", intent_hint="smalltalk"))
        self.assertFalse(self_discover.looks_smalltalk("preciso planejar a viagem com datas e orçamento"))

    def test_compose_skips_smalltalk_without_calling_client(self):
        client = RecordingClient(["plano"])
        self.assertIsNone(self_discover.compose_approach("oi", client))
        self.assertEqual(client.calls, [])

    def test_compose_returns_scaffold_for_substantive(self):
        client = RecordingClient(["passo 1\npasso 2"])
        out = self_discover.compose_approach("preciso organizar o orçamento do mês inteiro", client)
        self.assertEqual(out, "passo 1\npasso 2")

    def test_compose_returns_none_on_client_error(self):
        client = RecordingClient([], raises=True)
        self.assertIsNone(self_discover.compose_approach("preciso organizar o orçamento do mês", client))

    def test_compose_redacts_secrets_before_llm(self):
        # Entrada de canal é UNTRUSTED: segredo é redatado antes de chegar ao planejador.
        client = RecordingClient(["passo 1\npasso 2"])
        self_discover.compose_approach(
            "preciso configurar o deploy com a chave AIzaSyABCDEFGHIJKLMNOPQRSTUVWXYZ012345 hoje",
            client,
        )
        sent = client.calls[0]["user"]
        self.assertNotIn("AIzaSy", sent)
        self.assertIn("[secret]", sent)


# --------------------------- wiring no cérebro ---------------------------

class BrainWiringTests(unittest.TestCase):
    def tearDown(self):
        os.environ.pop("NEXUS_REFLEXION_ENABLED", None)
        os.environ.pop("NEXUS_SELF_DISCOVER_ENABLED", None)

    def test_reactive_reflexion_recovers_from_bad_json(self):
        os.environ["NEXUS_REFLEXION_ENABLED"] = "true"
        client = RecordingClient(["isto não é json", _GOOD])
        brain = NexusBrain(client=client)
        decision = brain.think(_ctx("anota: comprar pão amanhã"))
        self.assertEqual(decision.reply, "recuperado")  # retry salvou
        self.assertEqual(len(client.calls), 2)
        self.assertIn(reactive_retry_hint(), client.calls[1]["user"])  # dica corretiva no retry

    def test_without_reflexion_falls_back_on_bad_json(self):
        client = RecordingClient(["isto não é json"])  # reflexion OFF (default)
        brain = NexusBrain(client=client)
        decision = brain.think(_ctx("anota: comprar pão amanhã"))
        self.assertEqual(decision.intent, "conversation")  # fallback honesto
        self.assertEqual(len(client.calls), 1)  # nenhum retry

    def test_self_discover_prepends_plan_when_enabled(self):
        os.environ["NEXUS_SELF_DISCOVER_ENABLED"] = "true"
        client = RecordingClient(["passo a\npasso b", _GOOD])
        brain = NexusBrain(client=client)
        decision = brain.think(_ctx("preciso planejar a mudança de apartamento com prazos"))
        self.assertEqual(decision.reply, "recuperado")
        self.assertEqual(len(client.calls), 2)  # 1 plano + 1 resposta
        self.assertIn("PLANO DE RACIOCÍNIO", client.calls[1]["user"])


# --------------------------- sleep_time ---------------------------

class SleepTimeTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.store = MemoryAtlasStore(Path(self._tmp.name) / "atlas.sqlite3")

    def tearDown(self):
        self._tmp.cleanup()
        os.environ.pop("NEXUS_SLEEPTIME_ENABLED", None)
        os.environ.pop("NEXUS_SLEEPTIME_HOUR", None)

    def test_disabled_by_default(self):
        self.assertIsNone(maybe_sleep_time(self.store, datetime(2026, 6, 23, 4, 0)))

    def test_runs_once_per_day_when_enabled(self):
        os.environ["NEXUS_SLEEPTIME_ENABLED"] = "true"
        first = maybe_sleep_time(self.store, datetime(2026, 6, 23, 4, 0))
        self.assertIsNotNone(first)  # rodou (mesmo sem falhas: observations=0)
        second = maybe_sleep_time(self.store, datetime(2026, 6, 23, 5, 0))
        self.assertIsNone(second)  # já rodou hoje (cadência durável)

    def test_does_not_run_before_hour(self):
        os.environ["NEXUS_SLEEPTIME_ENABLED"] = "true"
        os.environ["NEXUS_SLEEPTIME_HOUR"] = "3"
        self.assertIsNone(maybe_sleep_time(self.store, datetime(2026, 6, 23, 1, 0)))  # 1h < 3h


if __name__ == "__main__":
    unittest.main()
