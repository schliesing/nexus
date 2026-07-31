"""RSI item 13 — cadência durável (settings) + lock + consolidação destrutiva em DRY-RUN."""

import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from nexus_core.brain import NexusBrain
from nexus_core.memory_atlas import MemoryAtlasStore
from nexus_core.proactive import consolidate_memory

from _fakes import ScriptedChatClient


def _seed(store, node_type, key, label="x"):
    with store._connect() as c:
        c.execute(
            "INSERT INTO graph_nodes (id,type,key,label,color,shape,created_at,updated_at,properties_json) "
            "VALUES (?,?,?,?,'#fff','sphere','t','t','{}')",
            (f"{node_type}:{key}", node_type, key, label),
        )


def _alive(store, ref):
    with store._connect() as c:
        row = c.execute("SELECT archived FROM graph_nodes WHERE id=?", (ref,)).fetchone()
    return row is not None and row["archived"] == 0


class CadenceDurableTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name) / "atlas.sqlite3"
        self.store = MemoryAtlasStore(self.path)
        self.t0 = datetime(2026, 6, 23, 9, 0, 0)

    def tearDown(self):
        self._tmp.cleanup()

    def test_should_run_first_time_then_respects_interval(self):
        self.assertTrue(self.store.cadence_should_run("consolidate", 3600, self.t0))
        self.store.cadence_mark_ran("consolidate", self.t0)
        # 30 min depois: ainda não
        self.assertFalse(self.store.cadence_should_run("consolidate", 3600, self.t0 + timedelta(minutes=30)))
        # 61 min depois: sim
        self.assertTrue(self.store.cadence_should_run("consolidate", 3600, self.t0 + timedelta(minutes=61)))

    def test_cadence_state_survives_restart(self):
        self.store.cadence_mark_ran("consolidate", self.t0)
        # "reinicia": novo store apontando pro mesmo banco
        store2 = MemoryAtlasStore(self.path)
        self.assertFalse(store2.cadence_should_run("consolidate", 3600, self.t0 + timedelta(minutes=10)))

    def test_lock_blocks_second_holder_until_expiry(self):
        self.assertTrue(self.store.cadence_try_lock("consolidate", self.t0, ttl_seconds=600))
        # segundo pedido enquanto vigente: negado
        self.assertFalse(self.store.cadence_try_lock("consolidate", self.t0 + timedelta(seconds=60), ttl_seconds=600))
        # depois do TTL: liberado
        self.assertTrue(self.store.cadence_try_lock("consolidate", self.t0 + timedelta(seconds=601), ttl_seconds=600))

    def test_release_lock_frees_immediately(self):
        self.assertTrue(self.store.cadence_try_lock("consolidate", self.t0, ttl_seconds=600))
        self.store.cadence_release_lock("consolidate")
        self.assertTrue(self.store.cadence_try_lock("consolidate", self.t0 + timedelta(seconds=1), ttl_seconds=600))

    def test_corrupted_last_value_defaults_to_run(self):
        self.store.set_setting("cadence.consolidate.last", "isto-nao-e-data")
        self.assertTrue(self.store.cadence_should_run("consolidate", 3600, self.t0))

    def test_lock_self_heals_corrupted_value(self):
        self.store.set_setting("cadence.consolidate.lock_until", "lixo")
        self.assertTrue(self.store.cadence_try_lock("consolidate", self.t0, ttl_seconds=600))

    def test_cadence_works_with_aware_utc(self):
        from datetime import timezone
        t = datetime(2026, 6, 23, 9, 0, tzinfo=timezone.utc)  # UTC absoluto (como o poller usa)
        self.assertTrue(self.store.cadence_should_run("consolidate", 3600, t))
        self.store.cadence_mark_ran("consolidate", t)
        self.assertFalse(self.store.cadence_should_run("consolidate", 3600, t + timedelta(minutes=30)))
        self.assertTrue(self.store.cadence_try_lock("consolidate", t, ttl_seconds=600))
        self.assertFalse(self.store.cadence_try_lock("consolidate", t + timedelta(seconds=60), ttl_seconds=600))


class ConsolidationDryRunTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.store = MemoryAtlasStore(Path(self._tmp.name) / "atlas.sqlite3")
        for k in ("rafael",):
            _seed(self.store, "person", k)
        _seed(self.store, "concept", "a", "duplicata")
        _seed(self.store, "concept", "b", "canônico")
        self.now = datetime(2026, 6, 23, 12, 0)

    def tearDown(self):
        self._tmp.cleanup()

    def _brain(self):
        return NexusBrain(client=ScriptedChatClient({
            "reply": "", "intent": "command",
            "merge": [{"from_key": "concept:a", "into_key": "concept:b"}],
        }))

    def test_uncorroborated_merge_skipped_when_overseer_off(self):
        # Overseer off + rótulos que NÃO batem ("duplicata"/"canônico", sem embeddings) =>
        # sem 2ª evidência, o auto-merge NÃO acontece e também não vira pergunta: fica de fora.
        stats = consolidate_memory(self.store, self._brain(), self.now, allow_merges=False)
        self.assertEqual(stats["merged"], 0)
        self.assertEqual(stats["skipped_merges"], 1)
        self.assertNotIn("dry_run", stats)
        self.assertTrue(_alive(self.store, "concept:a"))  # não fundiu sem corroboração

    def test_merges_apply_when_overseer_on(self):
        # Overseer ligado => funde tudo que o cérebro sugere, reversivelmente (soft/archive).
        stats = consolidate_memory(self.store, self._brain(), self.now, allow_merges=True)
        self.assertEqual(stats["merged"], 1)
        self.assertFalse(_alive(self.store, "concept:a"))  # arquivado (soft, reversível)

    def test_default_uses_overseer_flag_off_skips_uncorroborated(self):
        # sem allow_merges explícito e overseer desligado (default) => não funde a não-corroborada
        stats = consolidate_memory(self.store, self._brain(), self.now)
        self.assertEqual(stats["merged"], 0)
        self.assertTrue(_alive(self.store, "concept:a"))


if __name__ == "__main__":
    unittest.main()
