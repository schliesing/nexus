"""Follow-through de promessas — open_promises (filtro), mark_promise_nudged (cooldown/teto)
e reconcile_promises (cobra gentil + resolve por evidência)."""

import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

from nexus_core.memory_atlas import MemoryAtlasStore
from nexus_core.brain import NexusBrain
from nexus_core.proactive.promises import reconcile_promises

from _fakes import ScriptedChatClient

NOW = datetime(2026, 7, 24, 12, 0, tzinfo=timezone.utc)


def _made(days=0, hours=0):
    return (NOW - timedelta(days=days, hours=hours)).isoformat()


class _PromiseCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.store = MemoryAtlasStore(f"{self._tmp.name}/atlas.sqlite3")

    def tearDown(self):
        self._tmp.cleanup()

    def _task(self, key, label, *, created, props):
        con = sqlite3.connect(self.store.db_path)
        con.execute(
            "INSERT INTO graph_nodes (id,type,key,label,color,shape,created_at,updated_at,properties_json) "
            "VALUES (?,?,?,?,'#fff','sphere',?,?,?)",
            (f"task:{key}", "task", key, label, created, created, json.dumps(props)),
        )
        con.commit()
        con.close()


class OpenPromisesTests(_PromiseCase):
    def test_returns_open_promise_made_days_ago(self):
        self._task("msg-fulano", "Mandar mensagem pro Fulano", created=_made(3),
                   props={"promise": True, "status": "open"})
        out = self.store.open_promises(now=NOW)
        self.assertEqual([p["ref"] for p in out], ["task:msg-fulano"])

    def test_ignores_non_promise_done_recent_and_capped(self):
        self._task("trivial", "comprar pão", created=_made(3), props={"status": "open"})  # não é promise
        self._task("feita", "ligar", created=_made(3), props={"promise": True, "status": "done"})
        self._task("hoje", "mandar hoje", created=_made(hours=2),  # recente demais (<36h)
                   props={"promise": True, "status": "open"})
        self._task("capped", "cobrar João", created=_made(5),  # já cobrada o máximo
                   props={"promise": True, "status": "open", "promise_nudges": 3})
        self.assertEqual(self.store.open_promises(now=NOW), [])

    def test_cooldown_hides_recently_nudged(self):
        self._task("p", "mandar doc", created=_made(5),
                   props={"promise": True, "status": "open", "promise_nudged_at": _made(hours=10)})
        self.assertEqual(self.store.open_promises(now=NOW), [])  # cobrado há 10h < 72h de cooldown

    def test_mark_promise_nudged_bumps_and_cooldowns(self):
        self._task("p", "mandar doc", created=_made(5), props={"promise": True, "status": "open"})
        self.assertEqual(len(self.store.open_promises(now=NOW)), 1)
        self.assertTrue(self.store.mark_promise_nudged("task:p", now=NOW))
        self.assertEqual(self.store.open_promises(now=NOW), [])  # agora em cooldown


class ReconcilePromisesTests(_PromiseCase):
    def test_nudges_open_promise_then_cooldowns(self):
        self._task("msg-fulano", "Mandar mensagem pro Fulano", created=_made(3),
                   props={"promise": True, "status": "open"})
        brain = NexusBrain(client=ScriptedChatClient({
            "reply": "E aquela mensagem pro Fulano, conseguiu mandar?", "complete": [],
        }))
        res = reconcile_promises(self.store, None, brain, NOW)
        self.assertEqual(res["nudged"], 1)
        self.assertIn("Fulano", res["message"])
        self.assertEqual(self.store.open_promises(now=NOW), [])  # marcada => sai da mira

    def test_resolves_by_evidence_silently(self):
        self._task("msg-fulano", "Mandar mensagem pro Fulano", created=_made(3),
                   props={"promise": True, "status": "open"})
        brain = NexusBrain(client=ScriptedChatClient({"reply": "", "complete": ["task:msg-fulano"]}))
        res = reconcile_promises(self.store, None, brain, NOW)
        self.assertEqual(res["resolved"], 1)
        self.assertIsNone(res["message"])  # resolvida por evidência => silêncio
        con = sqlite3.connect(self.store.db_path)
        props = json.loads(con.execute("SELECT properties_json FROM graph_nodes WHERE id='task:msg-fulano'").fetchone()[0])
        con.close()
        self.assertEqual(props["status"], "done")

    def test_no_promises_is_silent(self):
        brain = NexusBrain(client=ScriptedChatClient({"reply": "oi"}))
        res = reconcile_promises(self.store, None, brain, NOW)
        self.assertIsNone(res["message"])
        self.assertEqual(res["resolved"], 0)


if __name__ == "__main__":
    unittest.main()
