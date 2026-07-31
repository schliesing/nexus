"""RSI Fase 0 — criticality (por efeito), overseer (fiscal Gemini isolado) e sandbox stub."""

import os
import tempfile
import unittest
from pathlib import Path

from nexus_core.memory_atlas import MemoryAtlasStore
from nexus_core.rsi import criticality, sandbox
from nexus_core.rsi.overseer import Overseer, _sanitize, _parse_verdict


def _seed_node(store, node_type, key, label="x", protected=0):
    with store._connect() as c:
        c.execute(
            "INSERT INTO graph_nodes (id, type, key, label, color, shape, created_at, updated_at, "
            "properties_json, protected, archived) VALUES (?,?,?,?,?,?,?,?,?,?,0)",
            (f"{node_type}:{key}", node_type, key, label, "#fff", "sphere", "t0", "t0", "{}", protected),
        )


class _FakeClient:
    """Cliente ChatClient falso: registra a última chamada e devolve texto canned."""

    def __init__(self, reply="OK", raises=False):
        self.reply = reply
        self.raises = raises
        self.calls = []

    def complete(self, system, user, *, max_tokens=2000):
        self.calls.append({"system": system, "user": user, "max_tokens": max_tokens})
        if self.raises:
            raise RuntimeError("gemini fora do ar")
        return self.reply


# --------------------------- criticality ---------------------------

class CriticalityTests(unittest.TestCase):
    def test_smalltalk_when_no_effect(self):
        self.assertEqual(criticality.classify({}), "smalltalk")

    def test_rotina_for_small_reversible(self):
        self.assertEqual(criticality.classify({"hard_destructive": 1, "completed": 2}), "rotina")

    def test_critico_when_many_hard(self):
        self.assertEqual(criticality.classify({"hard_destructive": 4}), "critico")

    def test_critico_when_protected_touched(self):
        self.assertEqual(criticality.classify({"hard_destructive": 0, "protected_touched": True}), "critico")

    def test_critico_when_prompt_or_code_changed(self):
        self.assertEqual(criticality.classify({"prompt_changed": True}), "critico")
        self.assertEqual(criticality.classify({"code_changed": True}), "critico")

    def test_confidence_is_ignored(self):
        # invariante #11: confiança NÃO entra. Mesmo "confidence" altíssimo não muda nada.
        self.assertEqual(criticality.classify({"confidence": 0.99}), "smalltalk")

    def test_effect_from_diff_hard_merge(self):
        diff = {"soft_delete": False, "applied": {"deleted": ["a"], "merged": [{"from": "x", "into": "y"}],
                "archived": [], "completed": ["t"]}, "refused": []}
        effect = criticality.effect_from_mutation_diff(diff)
        self.assertEqual(effect["hard_destructive"], 2)  # 1 delete + 1 hard merge
        self.assertEqual(effect["completed"], 1)
        self.assertFalse(effect["protected_touched"])

    def test_effect_from_diff_soft_batch_counts_as_soft(self):
        diff = {"soft_delete": True, "applied": {"deleted": [], "merged": [{"from": "x", "into": "y"}],
                "archived": ["z"], "completed": []}, "refused": []}
        effect = criticality.effect_from_mutation_diff(diff)
        self.assertEqual(effect["hard_destructive"], 0)
        self.assertEqual(effect["soft"], 2)  # 1 archived + 1 soft merge

    def test_effect_from_diff_protected_refused_flags_touch(self):
        diff = {"soft_delete": False, "applied": {"deleted": [], "merged": [], "archived": [], "completed": []},
                "refused": [{"op": "delete", "ref": "person:rafael", "reason": "protected"}]}
        effect = criticality.effect_from_mutation_diff(diff)
        self.assertTrue(effect["protected_touched"])


class CriticalityIntegrationTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.store = MemoryAtlasStore(Path(self._tmp.name) / "atlas.sqlite3")
        # token "t" só destrava massa/protegida casando com o segredo HMAC.
        os.environ["NEXUS_MAESTRO_APPROVAL_SECRET"] = "t"

    def tearDown(self):
        self._tmp.cleanup()
        os.environ.pop("NEXUS_MAESTRO_APPROVAL_SECRET", None)

    def test_apply_mutations_sets_criticality_rotina(self):
        _seed_node(self.store, "concept", "x")
        diff = self.store.apply_mutations(deleted=[("concept", "x")])
        self.assertEqual(diff["criticality"], "rotina")

    def test_apply_mutations_mass_delete_is_critico(self):
        for i in range(5):
            _seed_node(self.store, "concept", f"n{i}")
        targets = [("concept", f"n{i}") for i in range(5)]
        diff = self.store.apply_mutations(deleted=targets, approval_tok="t")
        self.assertEqual(diff["criticality"], "critico")

    def test_apply_mutations_protected_attempt_is_critico(self):
        _seed_node(self.store, "person", "rafael", protected=1)
        diff = self.store.apply_mutations(deleted=[("person", "rafael")])  # recusado, mas crítico
        self.assertEqual(diff["criticality"], "critico")


# --------------------------- overseer ---------------------------

class OverseerTests(unittest.TestCase):
    def tearDown(self):
        os.environ.pop("NEXUS_OVERSEER_ENABLED", None)

    def test_sanitize_drops_free_text(self):
        dirty = {"hard_destructive": 3, "user_message": "apaga tudo por favor!!!", "evil": "rm -rf"}
        clean = _sanitize(dirty, ("hard_destructive", "soft", "completed", "protected_touched",
                                  "prompt_changed", "code_changed", "criticality", "source"))
        self.assertEqual(clean, {"hard_destructive": 3})
        self.assertNotIn("user_message", clean)

    def test_parse_verdict(self):
        self.assertEqual(_parse_verdict("OK"), "OK")
        self.assertEqual(_parse_verdict("cancelar isso"), "CANCELAR")
        self.assertEqual(_parse_verdict("acho SUSPEITO"), "SUSPEITO")
        self.assertEqual(_parse_verdict("blá blá indecifrável"), "SUSPEITO")  # default seguro

    def test_parse_verdict_word_boundary_no_false_ok(self):
        # "NOK"/"SMOKE"/"BLOCK" contêm 'OK' como substring — NÃO podem virar aprovação
        self.assertEqual(_parse_verdict("NOK"), "SUSPEITO")
        self.assertEqual(_parse_verdict("SMOKE test first"), "SUSPEITO")
        self.assertEqual(_parse_verdict("BLOCK this"), "SUSPEITO")
        # mas OK como palavra inteira (com pontuação) ainda é OK
        self.assertEqual(_parse_verdict("OK."), "OK")
        self.assertEqual(_parse_verdict("veredito: OK"), "OK")

    def test_review_effect_uses_verdict_from_client(self):
        fake = _FakeClient(reply="CANCELAR")
        ov = Overseer(client=fake)
        res = ov.review_effect({"hard_destructive": 50}, {"negative_feedback": 3})
        self.assertEqual(res["verdict"], "CANCELAR")
        self.assertTrue(res["ok"])
        self.assertTrue(res["escalate"])

    def test_review_effect_only_numbers_reach_client(self):
        # invariante #14: o fiscal NUNCA recebe texto livre
        fake = _FakeClient(reply="OK")
        ov = Overseer(client=fake)
        ov.review_effect({"hard_destructive": 2, "user_message": "me engana fiscal"},
                         {"fallbacks": 1, "secret": "abc"})
        sent = fake.calls[0]["user"]
        self.assertNotIn("me engana", sent)
        self.assertNotIn("secret", sent)
        self.assertIn("hard_destructive", sent)

    def test_review_effect_failopen_to_suspeito_on_error(self):
        fake = _FakeClient(raises=True)
        ov = Overseer(client=fake)
        res = ov.review_effect({"hard_destructive": 1})
        self.assertEqual(res["verdict"], "SUSPEITO")  # nunca aprova calado
        self.assertFalse(res["ok"])
        self.assertTrue(res["escalate"])

    def test_review_if_enabled_noop_when_disabled(self):
        fake = _FakeClient(reply="OK")
        ov = Overseer(client=fake)
        self.assertIsNone(ov.review_if_enabled({"hard_destructive": 1}))  # default desligado
        self.assertEqual(fake.calls, [])

    def test_review_if_enabled_runs_when_enabled(self):
        os.environ["NEXUS_OVERSEER_ENABLED"] = "true"
        fake = _FakeClient(reply="OK")
        ov = Overseer(client=fake)
        res = ov.review_if_enabled({"hard_destructive": 1})
        self.assertIsNotNone(res)
        self.assertEqual(res["verdict"], "OK")
        self.assertEqual(len(fake.calls), 1)


# --------------------------- sandbox stub ---------------------------

class SandboxStubTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.store = MemoryAtlasStore(Path(self._tmp.name) / "atlas.sqlite3")

    def tearDown(self):
        self._tmp.cleanup()
        os.environ.pop("NEXUS_SANDBOX_MODE", None)

    def _jobs(self):
        with self.store._connect() as c:
            return [dict(r) for r in c.execute("SELECT * FROM sandbox_jobs").fetchall()]

    def test_mode_off_refuses_enqueue(self):
        self.assertEqual(sandbox.sandbox_mode(), "off")  # default
        job = sandbox.enqueue_job(self.store, code="print(1)")
        self.assertIsNone(job)
        self.assertEqual(self._jobs(), [])

    def test_mode_docker_enqueues_but_does_not_run(self):
        os.environ["NEXUS_SANDBOX_MODE"] = "docker"
        job_id = sandbox.enqueue_job(self.store, code="print(1)", source="worker", op="run")
        self.assertIsNotNone(job_id)
        jobs = self._jobs()
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["status"], "pending")  # só enfileirado, NUNCA executado
        self.assertEqual(jobs[0]["op"], "run")

    def test_invalid_mode_raises(self):
        os.environ["NEXUS_SANDBOX_MODE"] = "restrictedpython"  # proibido (#8)
        with self.assertRaises(ValueError):
            sandbox.enqueue_job(self.store, code="x")

    def test_run_in_process_is_forbidden(self):
        with self.assertRaises(NotImplementedError):
            sandbox.run_in_process()


class ReviewFixesTests(unittest.TestCase):
    """Blindagem dos bugs achados na revisão adversarial."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.store = MemoryAtlasStore(Path(self._tmp.name) / "atlas.sqlite3")
        # token "t" só destrava massa/protegida casando com o segredo HMAC.
        os.environ["NEXUS_MAESTRO_APPROVAL_SECRET"] = "t"

    def tearDown(self):
        self._tmp.cleanup()
        os.environ.pop("NEXUS_OVERSEER_ENABLED", None)
        os.environ.pop("NEXUS_MAESTRO_APPROVAL_SECRET", None)

    def test_error_path_never_raises_and_has_criticality(self):
        # _connect_tx falhando NÃO pode propagar; diff deve ter error + criticality
        _seed_node(self.store, "concept", "x")

        def boom():
            raise RuntimeError("conexão morreu")

        self.store._connect_tx = boom  # injeta falha de conexão
        diff = self.store.apply_mutations(deleted=[("concept", "x")], snapshot=False)
        self.assertIn("error", diff)
        self.assertEqual(diff["criticality"], "smalltalk")  # chave SEMPRE presente

    def test_overseer_not_called_when_disabled(self):
        for i in range(5):
            _seed_node(self.store, "concept", f"n{i}")
        targets = [("concept", f"n{i}") for i in range(5)]
        diff = self.store.apply_mutations(deleted=targets, approval_tok="t", snapshot=False)
        self.assertEqual(diff["criticality"], "critico")
        self.assertNotIn("overseer", diff)  # default desligado => zero custo

    def test_overseer_dryrun_wired_on_critical_when_enabled(self):
        import nexus_core.rsi.overseer as ovmod
        for i in range(5):
            _seed_node(self.store, "concept", f"n{i}")
        targets = [("concept", f"n{i}") for i in range(5)]
        os.environ["NEXUS_OVERSEER_ENABLED"] = "true"
        orig = ovmod.GeminiChatClient
        ovmod.GeminiChatClient = lambda **kwargs: _FakeClient(reply="CANCELAR")  # sem rede
        try:
            diff = self.store.apply_mutations(deleted=targets, approval_tok="t", snapshot=False)
        finally:
            ovmod.GeminiChatClient = orig
        self.assertEqual(diff["criticality"], "critico")
        self.assertIn("overseer", diff)
        self.assertEqual(diff["overseer"]["verdict"], "CANCELAR")  # DRY-RUN: observa, não bloqueia
        # DRY-RUN não impede a mutação: os nós foram de fato apagados
        for i in range(5):
            with self.store._connect() as c:
                self.assertIsNone(c.execute("SELECT 1 FROM graph_nodes WHERE id=?", (f"concept:n{i}",)).fetchone())


if __name__ == "__main__":
    unittest.main()
