"""RSI Fase B — skill library + promptbreeder + MAD debate.

Tudo OFF por padrão; nada executa código gerado (sandbox off => síntese bloqueada).
"""

import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from nexus_core.memory_atlas import MemoryAtlasStore
from nexus_core.rsi import config, mad, promptbreeder
from nexus_core.rsi.embeddings import cosine, from_json, lexical_overlap, to_json, build_embedder_from_env
from nexus_core.rsi.skills import SkillLibrary, ast_scan


class SeqClient:
    """Cliente LLM que devolve respostas em sequência (repete a última)."""

    def __init__(self, replies, raises=False):
        self.replies = [r if isinstance(r, str) else json.dumps(r) for r in replies]
        self.raises = raises
        self.calls = []

    def complete(self, system, user, *, max_tokens=2000):
        self.calls.append({"system": system, "user": user})
        if self.raises:
            raise RuntimeError("LLM fora do ar")
        return self.replies[min(len(self.calls) - 1, len(self.replies) - 1)]


class FakeEmbedder:
    """Embedder determinístico: vetor de contagem de 3 letras-âncora (a, b, c)."""

    def embed(self, text):
        t = (text or "").lower()
        return [float(t.count("a")), float(t.count("b")), float(t.count("c"))]


# --------------------------- config ---------------------------

class FaseBConfigTests(unittest.TestCase):
    def tearDown(self):
        for k in ("NEXUS_SKILL_LIBRARY_ENABLED", "NEXUS_PROMPTBREEDER_ENABLED",
                  "NEXUS_MAD_ENABLED", "NEXUS_EMBED_URL"):
            os.environ.pop(k, None)

    def test_all_off_by_default(self):
        self.assertFalse(config.skill_library_enabled())
        self.assertFalse(config.promptbreeder_enabled())
        self.assertFalse(config.mad_enabled())

    def test_embedder_none_without_url(self):
        self.assertIsNone(build_embedder_from_env())


# --------------------------- embeddings ---------------------------

class EmbeddingsTests(unittest.TestCase):
    def test_cosine(self):
        self.assertAlmostEqual(cosine([1, 0], [1, 0]), 1.0)
        self.assertAlmostEqual(cosine([1, 0], [0, 1]), 0.0)
        self.assertEqual(cosine([], [1]), 0.0)  # incompatível => 0
        self.assertEqual(cosine([0, 0], [1, 1]), 0.0)  # vetor nulo => 0

    def test_lexical_overlap(self):
        self.assertEqual(lexical_overlap("", "qualquer"), 0.0)
        self.assertGreater(lexical_overlap("orçamento mensal viagem", "planejar orçamento da viagem"), 0.0)
        self.assertEqual(lexical_overlap("xyzabc", "completamente diferente"), 0.0)

    def test_json_roundtrip(self):
        self.assertEqual(from_json(to_json([1.0, 2.0])), [1.0, 2.0])
        self.assertIsNone(to_json(None))
        self.assertIsNone(from_json(None))
        self.assertIsNone(from_json("não é json"))


# --------------------------- ast_scan ---------------------------

class AstScanTests(unittest.TestCase):
    def test_clean_code_passes(self):
        self.assertEqual(ast_scan("def add(a, b):\n    return a + b"), [])

    def test_rejects_forbidden_import(self):
        self.assertIn("forbidden_import:os", ast_scan("import os\nos.getcwd()"))
        self.assertIn("forbidden_import:subprocess", ast_scan("import subprocess"))

    def test_rejects_eval_exec(self):
        self.assertIn("forbidden_call:eval", ast_scan("eval('1+1')"))
        self.assertIn("forbidden_call:exec", ast_scan("exec('x=1')"))

    def test_rejects_dangerous_attr(self):
        self.assertTrue(any(v.startswith("forbidden_attr:") for v in ast_scan("foo.system('rm -rf /')")))

    def test_rejects_open_and_write(self):
        self.assertIn("forbidden_call:open", ast_scan("open('/data/rsi.HALT', 'w')"))

    def test_rejects_dangerous_dunder(self):
        self.assertIn("forbidden_dunder:__globals__", ast_scan("f.__globals__['x']"))
        self.assertTrue(any(v.startswith("forbidden_dunder:") for v in ast_scan("b = __builtins__")))

    def test_rejects_bare_builtin_reference(self):
        # `f = exec` sem chamada imediata também é barrado (não só `exec(...)`).
        self.assertIn("forbidden_name:exec", ast_scan("f = exec\nf('x=1')"))
        self.assertIn("forbidden_name:__import__", ast_scan("g = __import__"))

    def test_allows_legit_dunders(self):
        # __name__/__post_init__ são legítimos: NÃO podem virar falso-positivo.
        code = "def f():\n    if __name__ == '__main__':\n        return __doc__"
        self.assertEqual(ast_scan(code), [])

    def test_syntax_error_is_violation(self):
        self.assertTrue(any(v.startswith("syntax_error") for v in ast_scan("def broken(:")))


# --------------------------- skill library ---------------------------

class SkillLibraryTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.store = MemoryAtlasStore(Path(self._tmp.name) / "atlas.sqlite3")

    def tearDown(self):
        self._tmp.cleanup()
        os.environ.pop("NEXUS_SANDBOX_MODE", None)

    def test_store_and_retrieve_lexical(self):
        lib = SkillLibrary(self.store)  # sem embedder => lexical
        lib.store_skill(name="resumir edital", description="resume editais de licitação", code="x=1", tags="edital")
        self.store.set_skill_status(self.store.list_skills()[0]["id"], "active")
        out = lib.retrieve("preciso resumir um edital", k=3)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["name"], "resumir edital")

    def test_retrieve_empty_when_no_match(self):
        lib = SkillLibrary(self.store)
        sid = lib.store_skill(name="abc", description="def", code="x=1")
        self.store.set_skill_status(sid, "active")
        self.assertEqual(lib.retrieve("zzz nenhuma palavra parecida"), [])

    def test_retrieve_with_embedder(self):
        lib = SkillLibrary(self.store, embedder=FakeEmbedder())
        sid = lib.store_skill(name="aaa", description="aaa aaa", code="x=1")  # vetor [6,0,0]
        self.store.set_skill_status(sid, "active")
        out = lib.retrieve("aaaa", k=1)  # alta similaridade em 'a'
        self.assertEqual(len(out), 1)

    def test_request_synthesis_rejects_unsafe(self):
        lib = SkillLibrary(self.store)
        result = lib.request_synthesis(name="ruim", description="usa os", code="import os\nos.system('x')")
        self.assertEqual(result["status"], "rejected_unsafe")
        self.assertEqual(self.store.list_skills(), [])  # não guardou

    def test_request_synthesis_blocked_when_sandbox_off(self):
        lib = SkillLibrary(self.store)  # sandbox off (default)
        result = lib.request_synthesis(name="ok", description="soma", code="def s(a,b):\n  return a+b")
        self.assertEqual(result["status"], "blocked_sandbox_off")
        self.assertTrue(result["skill_id"].startswith("skill-"))
        self.assertEqual(self.store.get_skill(result["skill_id"])["status"], "candidate")

    def test_request_synthesis_queues_when_sandbox_docker(self):
        os.environ["NEXUS_SANDBOX_MODE"] = "docker"
        lib = SkillLibrary(self.store)
        result = lib.request_synthesis(name="ok", description="soma", code="def s(a,b):\n  return a+b")
        self.assertEqual(result["status"], "queued")
        self.assertIn("job_id", result)

    def test_promote_requires_independent_confirmation(self):
        lib = SkillLibrary(self.store)
        sid = lib.store_skill(name="x", description="y", code="x=1")
        self.assertFalse(lib.promote_if_ready(sid))  # 0 runs
        for _ in range(3):
            self.store.record_skill_run(sid, success=True)
        self.assertTrue(lib.promote_if_ready(sid))
        self.assertEqual(self.store.get_skill(sid)["status"], "active")

    def test_promote_blocked_if_runs_failed(self):
        lib = SkillLibrary(self.store)
        sid = lib.store_skill(name="x", description="y", code="x=1")
        for _ in range(3):
            self.store.record_skill_run(sid, success=False)  # rodou mas falhou
        self.assertFalse(lib.promote_if_ready(sid))  # runs ok, mas success=0

    def test_promote_blocked_if_insufficient_successes(self):
        # Edge perigoso: rodou as N vezes mas não passou em todas — NÃO promove.
        lib = SkillLibrary(self.store)
        sid = lib.store_skill(name="x", description="y", code="x=1")
        self.store.record_skill_run(sid, success=True)
        self.store.record_skill_run(sid, success=True)
        self.store.record_skill_run(sid, success=False)  # 3 runs, só 2 sucessos
        self.assertFalse(lib.promote_if_ready(sid))

    def test_set_skill_status_rejects_invalid(self):
        sid = SkillLibrary(self.store).store_skill(name="x", description="y", code="x=1")
        with self.assertRaises(ValueError):
            self.store.set_skill_status(sid, "compromised")


# --------------------------- promptbreeder ---------------------------

class PromptbreederTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.store = MemoryAtlasStore(Path(self._tmp.name) / "atlas.sqlite3")
        os.environ["NEXUS_MAESTRO_APPROVAL_SECRET"] = "maestro-ok"

    def tearDown(self):
        self._tmp.cleanup()
        os.environ.pop("NEXUS_MAESTRO_APPROVAL_SECRET", None)

    def test_get_prompt_default_then_override(self):
        self.assertEqual(promptbreeder.get_prompt(self.store, "base", "DEFAULT"), "DEFAULT")
        self.store.set_setting("prompt.base", "CUSTOM")
        self.assertEqual(promptbreeder.get_prompt(self.store, "base", "DEFAULT"), "CUSTOM")

    def test_fitness_penalizes_external_signals(self):
        clean = promptbreeder.fitness(self.store, now=datetime.now(timezone.utc))
        self.assertAlmostEqual(clean, 1.0)  # sem falhas => 1.0
        for _ in range(3):
            self.store.log_event(event_type="user.negative_feedback", component="pipeline", ok=0)
        worse = promptbreeder.fitness(self.store, now=datetime.now(timezone.utc))
        self.assertLess(worse, clean)

    def test_propose_variant(self):
        client = SeqClient(["NOVO PROMPT MELHOR"])
        out = promptbreeder.propose_variant(self.store, "base", "PROMPT ANTIGO", client)
        self.assertEqual(out, "NOVO PROMPT MELHOR")

    def test_apply_variant_without_token_only_stages(self):
        applied = promptbreeder.apply_variant(self.store, "base", "VARIANTE", approval_tok=None)
        self.assertFalse(applied)
        self.assertEqual(self.store.get_setting("prompt.base", ""), "")  # não ativou
        self.assertEqual(self.store.get_setting("prompt.base.proposed", ""), "VARIANTE")  # ficou staged

    def test_apply_variant_wrong_token_only_stages(self):
        # Truthiness não basta: token errado NÃO ativa (gate HMAC).
        applied = promptbreeder.apply_variant(self.store, "base", "VARIANTE", approval_tok="chute")
        self.assertFalse(applied)
        self.assertEqual(self.store.get_setting("prompt.base", ""), "")

    def test_apply_variant_with_token_activates_and_keeps_previous(self):
        self.store.set_setting("prompt.base", "ANTIGO")
        applied = promptbreeder.apply_variant(self.store, "base", "NOVO", approval_tok="maestro-ok")
        self.assertTrue(applied)
        self.assertEqual(self.store.get_setting("prompt.base", ""), "NOVO")
        self.assertEqual(self.store.get_setting("prompt.base.previous", ""), "ANTIGO")

    def test_rollback_restores_previous_and_is_not_reversible(self):
        self.store.set_setting("prompt.base", "ANTIGO")
        promptbreeder.apply_variant(self.store, "base", "NOVO", approval_tok="maestro-ok")
        self.assertTrue(promptbreeder.rollback_variant(self.store, "base"))
        self.assertEqual(self.store.get_setting("prompt.base", ""), "ANTIGO")
        # chamar de novo NÃO desfaz o rollback (previous foi consumido)
        self.assertFalse(promptbreeder.rollback_variant(self.store, "base"))
        self.assertEqual(self.store.get_setting("prompt.base", ""), "ANTIGO")


# --------------------------- MAD debate ---------------------------

class MadDebateTests(unittest.TestCase):
    def test_converges_when_challenger_agrees(self):
        proposer = SeqClient(["minha proposta"])
        challenger = SeqClient(["CONCORDO, está sólido"])
        result = mad.debate("devo apagar 50 nós?", proposer, challenger, rounds=2)
        self.assertTrue(result["converged"])
        self.assertEqual(result["answer"], "minha proposta")
        self.assertEqual(len(proposer.calls), 1)
        self.assertEqual(len(challenger.calls), 1)

    def test_diverges_when_challenger_keeps_disagreeing(self):
        proposer = SeqClient(["ans1", "ans2", "ans3"])
        challenger = SeqClient(["DISCORDO, risco alto"])
        result = mad.debate("questão crítica", proposer, challenger, rounds=2)
        self.assertFalse(result["converged"])
        self.assertEqual(result["rounds_used"], 2)

    def test_failsafe_on_proposer_error(self):
        result = mad.debate("q", SeqClient([], raises=True), SeqClient(["x"]), rounds=2)
        self.assertIsNone(result["answer"])
        self.assertFalse(result["converged"])
        self.assertIn("error", result)


if __name__ == "__main__":
    unittest.main()
