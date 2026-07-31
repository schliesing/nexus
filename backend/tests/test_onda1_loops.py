"""Onda 0/1 — fecha os ciclos: sonho sem drift, boletim gateado, merge por botão,
vizinhos por embedding na consolidação e faxina de tarefas paradas."""

import json
import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from nexus_core.brain import NexusBrain
from nexus_core.memory_atlas import MemoryAtlasStore
from nexus_core.proactive import consolidate_memory
from nexus_core.proactive.approvals import (
    handle_merge_action,
    handle_stale_action,
    merge_proposal_message,
    parse_callback,
    stale_task_message,
)
from nexus_core.proactive.sleep_time import maybe_sleep_time
from nexus_core.rsi.report import build_daily_report_if_notable

from _fakes import ScriptedChatClient


def _insert_node(db_path, node_id, node_type, key, label, *, props="{}", created="t", updated="t"):
    con = sqlite3.connect(db_path)
    con.execute(
        "INSERT INTO graph_nodes (id,type,key,label,color,shape,created_at,updated_at,properties_json) "
        "VALUES (?,?,?,?,'#fff','sphere',?,?,?)",
        (node_id, node_type, key, label, created, updated, props),
    )
    con.commit()
    con.close()


class _StoreTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.store = MemoryAtlasStore(Path(self._tmp.name) / "atlas.sqlite3")

    def tearDown(self):
        self._tmp.cleanup()


class SleepTimeDateGuardTests(_StoreTestCase):
    def tearDown(self):
        super().tearDown()
        os.environ.pop("NEXUS_SLEEPTIME_ENABLED", None)

    def test_runs_next_morning_even_if_last_run_was_midday(self):
        """Regressão do drift: cadência por intervalo (20h) fazia o sonho do meio-dia
        BLOQUEAR o das 3h do dia seguinte (só 15h decorridas). Guarda por data resolve."""
        os.environ["NEXUS_SLEEPTIME_ENABLED"] = "true"
        self.store.set_setting("cadence.sleeptime.last_date", "2026-06-22")
        self.store.cadence_mark_ran("sleeptime", datetime(2026, 6, 22, 15, 0, tzinfo=timezone.utc))
        result = maybe_sleep_time(self.store, datetime(2026, 6, 23, 3, 0))
        self.assertIsNotNone(result)  # é outro dia: roda

    def test_does_not_run_twice_same_date(self):
        os.environ["NEXUS_SLEEPTIME_ENABLED"] = "true"
        first = maybe_sleep_time(self.store, datetime(2026, 6, 23, 4, 0))
        self.assertIsNotNone(first)
        second = maybe_sleep_time(self.store, datetime(2026, 6, 23, 12, 0))
        self.assertIsNone(second)


class GatedReportTests(_StoreTestCase):
    def test_calm_weekday_is_silent(self):
        # 2026-06-23 é terça: dia redondo => None (nada de boletim-ruído).
        self.assertIsNone(build_daily_report_if_notable(self.store, datetime(2026, 6, 23, 6, 0, tzinfo=timezone.utc)))

    def test_problem_day_reports(self):
        self.store.log_event(event_type="voice.low_quality", component="pipeline", ok=0)
        text = build_daily_report_if_notable(self.store, datetime(2026, 6, 23, 6, 0, tzinfo=timezone.utc))
        self.assertIsNotNone(text)
        self.assertIn("Boletim", text)

    def test_sunday_sends_weekly_summary_even_when_calm(self):
        # 2026-06-28 é domingo: resumo da semana sai sempre, com o período no título.
        text = build_daily_report_if_notable(self.store, datetime(2026, 6, 28, 6, 0, tzinfo=timezone.utc))
        self.assertIsNotNone(text)
        self.assertIn("últimos 7 dias", text)


class MergeProposalStoreTests(_StoreTestCase):
    def test_add_and_dedupe(self):
        pid = self.store.add_merge_proposal(from_ref="note:a", into_ref="note:b")
        self.assertIsNotNone(pid)
        # Mesmo par de novo => None (não re-pergunta), inclusive depois de decidido.
        self.assertIsNone(self.store.add_merge_proposal(from_ref="note:a", into_ref="note:b"))
        self.store.set_merge_proposal_status(pid, "rejected")
        self.assertIsNone(self.store.add_merge_proposal(from_ref="note:a", into_ref="note:b"))
        # Par com status 'failed' pode voltar.
        pid2 = self.store.add_merge_proposal(from_ref="note:c", into_ref="note:d")
        self.store.set_merge_proposal_status(pid2, "failed")
        self.assertIsNotNone(self.store.add_merge_proposal(from_ref="note:c", into_ref="note:d"))

    def test_self_merge_refused(self):
        self.assertIsNone(self.store.add_merge_proposal(from_ref="note:a", into_ref="note:a"))


class ConsolidationProposalTests(_StoreTestCase):
    def setUp(self):
        super().setUp()
        for nid, t, k, label in [
            ("person:rafael", "person", "rafael", "Rafael"),
            ("note:treino", "note", "treino", "Treino na academia"),
            ("note:treino-2", "note", "treino-2", "Treino academia de novo"),
        ]:
            _insert_node(self.store.db_path, nid, t, k, label)

    def test_autonomous_merge_applies_reversibly_without_asking(self):
        # Sem overseer, a duplicata CORROBORADA (rótulos batem: "treino"/"academia") é fundida
        # SOZINHA e reversivelmente — nada de botão/proposta pro Rafa (resolve-e-avisa).
        brain = NexusBrain(client=ScriptedChatClient({
            "reply": "",
            "merge": [{"from_key": "note:treino-2", "into_key": "note:treino"}],
        }))
        stats = consolidate_memory(self.store, brain, datetime(2026, 6, 23, 12, 0))
        self.assertEqual(stats["merged"], 1)
        self.assertEqual(len(stats["auto_merged"]), 1)
        self.assertNotIn("dry_run", stats)  # comportamento antigo aposentado
        self.assertEqual(self.store.pending_merge_proposals(), [])  # nenhuma pergunta pendente
        con = sqlite3.connect(self.store.db_path)
        archived = con.execute("SELECT archived FROM graph_nodes WHERE id='note:treino-2'").fetchone()[0]
        con.close()
        self.assertEqual(archived, 1)  # soft: origem arquivada, reversível

    def test_uncorroborated_merge_is_skipped_not_asked(self):
        # Duplicata SEM corroboração (rótulos não batem, sem embeddings) NÃO é fundida no
        # automático e também NÃO vira pergunta — fica de fora, silenciosa.
        _insert_node(self.store.db_path, "note:xyz", "note", "xyz", "Assunto totalmente diferente")
        brain = NexusBrain(client=ScriptedChatClient({
            "reply": "",
            "merge": [{"from_key": "note:xyz", "into_key": "note:treino"}],
        }))
        stats = consolidate_memory(self.store, brain, datetime(2026, 6, 23, 12, 0))
        self.assertEqual(stats["merged"], 0)
        self.assertEqual(stats["skipped_merges"], 1)
        self.assertEqual(self.store.pending_merge_proposals(), [])


class MergeActionTests(_StoreTestCase):
    SECRET = "segredo-de-teste"

    def setUp(self):
        super().setUp()
        os.environ["NEXUS_MAESTRO_APPROVAL_SECRET"] = self.SECRET
        _insert_node(self.store.db_path, "note:dup", "note", "dup", "Duplicada")
        _insert_node(self.store.db_path, "note:canon", "note", "canon", "Canônica")
        self.store.connect_existing([("note:dup", "relates_to", "note:canon")])

    def tearDown(self):
        super().tearDown()
        os.environ.pop("NEXUS_MAESTRO_APPROVAL_SECRET", None)

    def test_approve_merges_soft_and_marks_status(self):
        pid = self.store.add_merge_proposal(from_ref="note:dup", into_ref="note:canon")
        text = handle_merge_action(self.store, "ok", pid, self.SECRET)
        self.assertIn("✅", text)
        self.assertEqual(self.store.get_merge_proposal(pid)["status"], "approved")
        con = sqlite3.connect(self.store.db_path)
        archived = con.execute("SELECT archived FROM graph_nodes WHERE id='note:dup'").fetchone()[0]
        con.close()
        self.assertEqual(archived, 1)  # soft: origem arquivada, reversível

    def test_reject_keeps_nodes_and_marks_status(self):
        pid = self.store.add_merge_proposal(from_ref="note:dup", into_ref="note:canon")
        text = handle_merge_action(self.store, "no", pid, self.SECRET)
        self.assertIn("❌", text)
        self.assertEqual(self.store.get_merge_proposal(pid)["status"], "rejected")

    def test_without_token_fails_closed(self):
        pid = self.store.add_merge_proposal(from_ref="note:dup", into_ref="note:canon")
        text = handle_merge_action(self.store, "ok", pid, None)
        self.assertIn("⚠️", text)
        self.assertEqual(self.store.get_merge_proposal(pid)["status"], "pending")


class NeighborHintsTests(_StoreTestCase):
    def _set_embedding(self, node_id, vec):
        con = sqlite3.connect(self.store.db_path)
        con.execute(
            "UPDATE graph_nodes SET embedding_json=? WHERE id=?", (json.dumps(vec), node_id)
        )
        con.commit()
        con.close()

    def test_hints_rank_by_cosine(self):
        _insert_node(self.store.db_path, "note:a", "note", "a", "A")
        _insert_node(self.store.db_path, "note:b", "note", "b", "B")
        _insert_node(self.store.db_path, "note:c", "note", "c", "C")
        self._set_embedding("note:a", [1.0, 0.0, 0.0])
        self._set_embedding("note:b", [0.98, 0.2, 0.0])   # quase igual a A
        self._set_embedding("note:c", [0.0, 1.0, 0.0])    # ortogonal
        hints = self.store.neighbor_hints(["note:a"], top_k=2, min_score=0.5)
        self.assertEqual(hints["note:a"], ["note:b"])

    def test_no_embeddings_means_no_hints(self):
        _insert_node(self.store.db_path, "note:x", "note", "x", "X")
        self.assertEqual(self.store.neighbor_hints(["note:x"]), {})


class StaleTaskTests(_StoreTestCase):
    def setUp(self):
        super().setUp()
        old = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
        fresh = datetime.now(timezone.utc).isoformat()
        _insert_node(self.store.db_path, "task:velha", "task", "velha", "Tarefa velha",
                     created=old, updated=old)
        _insert_node(self.store.db_path, "task:feita", "task", "feita", "Tarefa feita",
                     props='{"status": "done"}', created=old, updated=old)
        _insert_node(self.store.db_path, "task:nova", "task", "nova", "Tarefa nova",
                     created=fresh, updated=fresh)

    def test_finds_only_old_open_tasks(self):
        stale = self.store.stale_open_tasks(days=14, limit=5)
        self.assertEqual([t["ref"] for t in stale], ["task:velha"])

    def test_keep_touches_and_removes_from_next_sweep(self):
        stale = self.store.stale_open_tasks(days=14, limit=5)
        text = handle_stale_action(self.store, "keep", str(stale[0]["rowid"]))
        self.assertIn("⏳", text)
        self.assertEqual(self.store.stale_open_tasks(days=14, limit=5), [])

    def test_done_marks_status(self):
        stale = self.store.stale_open_tasks(days=14, limit=5)
        text = handle_stale_action(self.store, "done", str(stale[0]["rowid"]))
        self.assertIn("✅", text)
        con = sqlite3.connect(self.store.db_path)
        props = json.loads(con.execute(
            "SELECT properties_json FROM graph_nodes WHERE id='task:velha'"
        ).fetchone()[0])
        con.close()
        self.assertEqual(props["status"], "done")

    def test_arch_soft_deletes(self):
        stale = self.store.stale_open_tasks(days=14, limit=5)
        text = handle_stale_action(self.store, "arch", str(stale[0]["rowid"]))
        self.assertIn("🗄️", text)
        con = sqlite3.connect(self.store.db_path)
        archived = con.execute("SELECT archived FROM graph_nodes WHERE id='task:velha'").fetchone()[0]
        con.close()
        self.assertEqual(archived, 1)


class ReconcileStaleTasksTests(_StoreTestCase):
    """Faxina 1.1: resolve por evidência e reporta — não pergunta em lote (feedback 2026-07-17)."""

    def setUp(self):
        super().setUp()
        from nexus_core.conversation.history import ConversationStore
        old = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
        _insert_node(self.store.db_path, "task:pagar-marcal", "task", "pagar-marcal",
                     "Pagar o Marçal", created=old, updated=old)
        _insert_node(self.store.db_path, "task:corrida-velha", "task", "corrida-velha",
                     "Corrida de um dia que passou", created=old, updated=old)
        _insert_node(self.store.db_path, "task:contrato-gp", "task", "contrato-gp",
                     "Ajustar contrato da GP", created=old, updated=old)
        self.conversation = ConversationStore(self.store.db_path)
        self.conversation.append("u1", "user", "o pagamento do Marçal já foi feito ontem")

    def _reconcile(self, reply_payload):
        from nexus_core.proactive.stale_tasks import reconcile_stale_tasks
        brain = NexusBrain(client=ScriptedChatClient(reply_payload))
        return reconcile_stale_tasks(self.store, self.conversation, brain, datetime(2026, 7, 17, 10, 0))

    def test_resolves_by_evidence_and_reports_once(self):
        result = self._reconcile({
            "reply": "Faxina: conclui o pagamento do Marçal que você disse que fez; arquivei a corrida antiga.",
            "complete": ["task:pagar-marcal"],
            "delete": ["task:corrida-velha"],
        })
        self.assertEqual(result["completed"], 1)
        self.assertEqual(result["archived"], 1)
        self.assertEqual(result["kept"], 1)
        self.assertIn("Marçal", result["message"])
        con = sqlite3.connect(self.store.db_path)
        props = json.loads(con.execute(
            "SELECT properties_json FROM graph_nodes WHERE id='task:pagar-marcal'").fetchone()[0])
        archived = con.execute(
            "SELECT archived FROM graph_nodes WHERE id='task:corrida-velha'").fetchone()[0]
        con.close()
        self.assertEqual(props["status"], "done")
        self.assertEqual(archived, 1)  # soft: reversível
        # A mantida foi tocada: sai da mira do próximo ciclo.
        self.assertEqual(self.store.stale_open_tasks(days=14), [])

    def test_ignores_keys_the_brain_invented(self):
        result = self._reconcile({
            "reply": "ok",
            "complete": ["task:nao-existe"],
            "delete": ["person:rafael"],
        })
        self.assertEqual(result["completed"], 0)
        self.assertEqual(result["archived"], 0)
        self.assertIsNone(result["message"])  # nada resolvido => silêncio

    def test_brain_fallback_means_silence_not_solucos(self):
        # JSON quebrado => decisão-fallback ("tive um soluço...") NÃO pode virar o resumo da faxina.
        result = self._reconcile("isto não é json")
        self.assertEqual(result["completed"], 0)
        self.assertIsNone(result["message"])

    def test_no_stale_tasks_is_silent(self):
        from nexus_core.proactive.stale_tasks import reconcile_stale_tasks
        empty_store = MemoryAtlasStore(Path(self._tmp.name) / "empty.sqlite3")
        result = reconcile_stale_tasks(empty_store, None, NexusBrain(client=ScriptedChatClient({"reply": "x"})))
        self.assertEqual(result, {"completed": 0, "archived": 0, "kept": 0, "message": None})


class CallbackParsingTests(unittest.TestCase):
    def test_valid_callbacks(self):
        self.assertEqual(parse_callback("mrg:ok:mprop-abc"), ("mrg", "ok", "mprop-abc"))
        self.assertEqual(parse_callback("stk:keep:42"), ("stk", "keep", "42"))

    def test_invalid_callbacks(self):
        for bad in ("", "mrg:ok", "mrg:boom:x", "stk:ok:1", "outro:ok:x", "mrg:ok:"):
            self.assertIsNone(parse_callback(bad), bad)

    def test_messages_fit_telegram_callback_limit(self):
        _, kb = merge_proposal_message({"id": "mprop-" + "f" * 16, "from": "note:a", "into": "note:b"})
        _, kb2 = stale_task_message({"rowid": 99999999, "label": "x", "since": "2026-01-01"})
        for keyboard in (kb, kb2):
            for row in keyboard["inline_keyboard"]:
                for button in row:
                    self.assertLessEqual(len(button["callback_data"].encode()), 64)


if __name__ == "__main__":
    unittest.main()
