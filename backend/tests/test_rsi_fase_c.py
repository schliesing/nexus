"""RSI Fase C — integrity guard + self_edit (propõe, nunca aplica) + archive + echo.

Tudo OFF por padrão. self_edit NUNCA escreve arquivo; echo nunca realimenta sem
confirmação externa do Rafa.
"""

import os
import tempfile
import unittest
from pathlib import Path

from nexus_core.memory_atlas import MemoryAtlasStore
from nexus_core.proactive import approvals
from nexus_core.brain import NexusBrain
from nexus_core.rsi import archive, config, echo, integrity, self_edit, self_improve


class SeqClient:
    def __init__(self, replies, raises=False):
        self.replies = list(replies)
        self.raises = raises
        self.calls = []

    def complete(self, system, user, *, max_tokens=2000):
        self.calls.append({"system": system, "user": user})
        if self.raises:
            raise RuntimeError("LLM fora do ar")
        return self.replies[min(len(self.calls) - 1, len(self.replies) - 1)]


# --------------------------- config ---------------------------

class FaseCConfigTests(unittest.TestCase):
    def tearDown(self):
        for k in ("NEXUS_SELF_EDIT_ENABLED", "NEXUS_ECHO_ENABLED"):
            os.environ.pop(k, None)

    def test_off_by_default(self):
        self.assertFalse(config.self_edit_enabled())
        self.assertFalse(config.echo_enabled())


# --------------------------- integrity ---------------------------

class IntegrityTests(unittest.TestCase):
    def test_file_hashes_covers_immutable_list(self):
        hashes = integrity.file_hashes()
        for rel in integrity.IMMUTABLE_FILES:
            self.assertIn(rel, hashes)
            self.assertNotEqual(hashes[rel], "<missing>")  # todos existem no repo

    def test_verify_clean_when_baseline_matches(self):
        baseline = integrity.file_hashes()
        self.assertEqual(integrity.verify(baseline), [])

    def test_verify_detects_tampering(self):
        baseline = dict(integrity.file_hashes())
        baseline["security.py"] = "0" * 64  # simula lacre rompido
        self.assertEqual(integrity.verify(baseline), ["security.py"])

    def test_is_immutable(self):
        self.assertTrue(integrity.is_immutable("security.py"))
        self.assertTrue(integrity.is_immutable("rsi/overseer.py"))
        self.assertFalse(integrity.is_immutable("brain/prompt.py"))


# --------------------------- self_edit ---------------------------

class SelfEditTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.store = MemoryAtlasStore(Path(self._tmp.name) / "atlas.sqlite3")
        # Baseline confiável (hashes reais dos arquivos) congelado como no boot — sem ele o
        # propose recusa fail-closed (novo comportamento; ver test_refuses_without_baseline).
        integrity.persist_baseline(self.store)

    def tearDown(self):
        self._tmp.cleanup()
        os.environ.pop("NEXUS_SANDBOX_MODE", None)

    def test_refuses_without_baseline(self):
        # Store SEM baseline persistido: propose recusa (não auto-captura hash consigo mesmo).
        fresh = MemoryAtlasStore(Path(self._tmp.name) / "no_baseline.sqlite3")
        result = self_edit.propose_self_edit(
            fresh, target_path="models.py", new_content="X=1", reason="r",
        )
        self.assertEqual(result["status"], "sealed_broken")
        self.assertIn("<no_baseline>", result["changed"])

    def test_propose_whitelisted_blocked_when_sandbox_off(self):
        result = self_edit.propose_self_edit(
            self.store, target_path="brain/prompt.py",
            new_content="SYSTEM = 'novo prompt'\n", reason="clareza",
        )
        self.assertEqual(result["status"], "blocked_sandbox_off")
        self.assertTrue(result["proposal_id"].startswith("edit-"))
        self.assertEqual(len(self.store.list_self_edit_proposals(status="pending")), 1)

    def test_propose_queues_when_sandbox_docker(self):
        os.environ["NEXUS_SANDBOX_MODE"] = "docker"
        result = self_edit.propose_self_edit(
            self.store, target_path="models.py", new_content="X = 1\n", reason="x",
        )
        self.assertEqual(result["status"], "queued")
        self.assertIn("job_id", result)

    def test_rejects_immutable_target(self):
        for target in ("security.py", "rsi/overseer.py", "rsi/sandbox.py"):
            result = self_edit.propose_self_edit(
                self.store, target_path=target, new_content="X=1", reason="r",
            )
            self.assertEqual(result["status"], "rejected_target", target)

    def test_rejects_path_traversal(self):
        for target in ("../etc/passwd", "/etc/passwd", "brain/../security.py"):
            result = self_edit.propose_self_edit(
                self.store, target_path=target, new_content="X=1", reason="r",
            )
            self.assertEqual(result["status"], "rejected_target", target)

    def test_rejects_non_whitelisted_target(self):
        result = self_edit.propose_self_edit(
            self.store, target_path="channel_adapters.py", new_content="X=1", reason="r",
        )
        self.assertEqual(result["status"], "rejected_target")

    def test_rejects_unsafe_content(self):
        result = self_edit.propose_self_edit(
            self.store, target_path="models.py",
            new_content="import os\nos.system('rm -rf /')", reason="r",
        )
        self.assertEqual(result["status"], "rejected_unsafe")
        self.assertEqual(self.store.list_self_edit_proposals(), [])  # não registra inseguro

    def test_sealed_broken_blocks_everything(self):
        baseline = dict(integrity.file_hashes())
        baseline["security.py"] = "0" * 64  # lacre rompido
        result = self_edit.propose_self_edit(
            self.store, target_path="brain/prompt.py", new_content="X=1",
            reason="r", baseline=baseline,
        )
        self.assertEqual(result["status"], "sealed_broken")
        self.assertIn("security.py", result["changed"])

    def test_apply_is_forbidden(self):
        with self.assertRaises(NotImplementedError):
            self_edit.apply_self_edit()


class SelfEditApprovalTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.store = MemoryAtlasStore(Path(self._tmp.name) / "atlas.sqlite3")
        self.pid = self.store.add_self_edit_proposal(
            target_path="brain/prompt.py", reason="clareza", content="X = 1\n"
        )

    def tearDown(self):
        self._tmp.cleanup()
        os.environ.pop("NEXUS_MAESTRO_APPROVAL_SECRET", None)

    def test_approve_requires_valid_maestro_token(self):
        os.environ["NEXUS_MAESTRO_APPROVAL_SECRET"] = "seg"
        msg = approvals.handle_self_edit_action(self.store, "ok", self.pid, "errado")
        self.assertIn("não autorizo", msg.lower())
        self.assertEqual(self.store.get_self_edit_proposal(self.pid)["status"], "pending")

    def test_approve_with_token_marks_approved(self):
        os.environ["NEXUS_MAESTRO_APPROVAL_SECRET"] = "seg"
        approvals.handle_self_edit_action(self.store, "ok", self.pid, "seg")
        self.assertEqual(self.store.get_self_edit_proposal(self.pid)["status"], "approved")

    def test_reject_marks_rejected(self):
        approvals.handle_self_edit_action(self.store, "no", self.pid, None)
        self.assertEqual(self.store.get_self_edit_proposal(self.pid)["status"], "rejected")

    def test_callback_parse_roundtrip(self):
        _, keyboard = approvals.self_edit_message(
            {"id": self.pid, "target_path": "brain/prompt.py", "reason": "r"}
        )
        data = keyboard["inline_keyboard"][0][0]["callback_data"]
        self.assertEqual(approvals.parse_callback(data), ("sed", "ok", self.pid))


# --------------------------- archive ---------------------------

class SelfImproveGatingTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.store = MemoryAtlasStore(Path(self._tmp.name) / "atlas.sqlite3")
        self.brain = NexusBrain(client=_ConstClient("SYSTEM='x'\n"))

    def tearDown(self):
        self._tmp.cleanup()
        os.environ.pop("NEXUS_SELF_EDIT_ENABLED", None)

    def test_gated_off_returns_none(self):
        os.environ.pop("NEXUS_SELF_EDIT_ENABLED", None)
        self.assertIsNone(self_improve.maybe_propose_prompt_improvement(self.store, self.brain))

    def test_enabled_but_no_failures_returns_none(self):
        os.environ["NEXUS_SELF_EDIT_ENABLED"] = "true"
        # Sem eventos de falha registrados => abaixo do limiar => não propõe (não gasta LLM).
        self.assertIsNone(self_improve.maybe_propose_prompt_improvement(self.store, self.brain))


class _ConstClient:
    def __init__(self, reply):
        self.reply = reply

    def complete(self, system, user, *, max_tokens=2000):
        return self.reply


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.store = MemoryAtlasStore(Path(self._tmp.name) / "atlas.sqlite3")
        self.arc = archive.VariantArchive(self.store)

    def tearDown(self):
        self._tmp.cleanup()

    def test_record_and_get(self):
        vid = self.arc.record(kind="prompt", summary="variante A", fitness=0.8)
        got = self.store.get_variant(vid)
        self.assertEqual(got["kind"], "prompt")
        self.assertAlmostEqual(got["fitness"], 0.8)

    def test_lineage_chain(self):
        root = self.arc.record(kind="prompt", summary="raiz")
        child = self.arc.record(kind="prompt", summary="filho", parent_id=root)
        grand = self.arc.record(kind="prompt", summary="neto", parent_id=child)
        chain = self.arc.lineage(grand)
        self.assertEqual([c["summary"] for c in chain], ["neto", "filho", "raiz"])

    def test_best_by_fitness(self):
        self.arc.record(kind="prompt", summary="fraca", fitness=0.2)
        self.arc.record(kind="prompt", summary="forte", fitness=0.9)
        best = self.arc.best(kind="prompt", limit=1)
        self.assertEqual(best[0]["summary"], "forte")


# --------------------------- echo ---------------------------

class EchoTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.store = MemoryAtlasStore(Path(self._tmp.name) / "atlas.sqlite3")

    def tearDown(self):
        self._tmp.cleanup()

    def test_generate_hindsight_stores_uncorroborated(self):
        client = SeqClient(["da próxima, pedir o áudio de novo antes de responder"])
        obs_id = echo.generate_hindsight(self.store, {"voice.low_quality": 3}, client)
        self.assertIsNotNone(obs_id)
        obs = self.store.recent_self_observations()
        self.assertEqual(obs[0]["kind"], "echo")
        self.assertEqual(obs[0]["corroborated"], 0)  # nasce inerte

    def test_generate_skips_empty_counts(self):
        self.assertIsNone(echo.generate_hindsight(self.store, {}, SeqClient(["x"])))

    def test_generate_skips_all_zero_counts(self):
        # dict com só zeros = nenhuma falha real; não chama LLM nem gera lição.
        client = SeqClient(["não devia rodar"])
        self.assertIsNone(echo.generate_hindsight(self.store, {"timeout": 0}, client))
        self.assertEqual(client.calls, [])

    def test_generate_skips_nada(self):
        self.assertIsNone(echo.generate_hindsight(self.store, {"x": 1}, SeqClient(["NADA"])))

    def test_promote_requires_external_confirmation(self):
        obs_id = echo.generate_hindsight(self.store, {"x": 2}, SeqClient(["lição útil aqui"]))
        self.assertFalse(echo.promote_hindsight(self.store, obs_id, rafa_confirmed=False))
        self.assertEqual(self.store.recent_self_observations()[0]["corroborated"], 0)
        self.assertTrue(echo.promote_hindsight(self.store, obs_id, rafa_confirmed=True))
        self.assertEqual(self.store.recent_self_observations()[0]["corroborated"], 1)


if __name__ == "__main__":
    unittest.main()
