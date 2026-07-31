"""Endurecimento RSI (pós-auditoria): ast_scan dunders, rollback do 1º apply, CB-3 soft-mass,
smalltalk por prefixo, segregação do ECHO, config.py imutável."""

import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

from nexus_core.brain.prompt import PERSONA, build_system_prompt
from nexus_core.memory_atlas import MemoryAtlasStore
from nexus_core.proactive import approvals
from nexus_core.rsi import echo, integrity, promptbreeder as pb
from nexus_core.rsi.skills import ast_scan
from nexus_core.rsi.self_discover import looks_smalltalk


class _StoreCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.store = MemoryAtlasStore(Path(self._tmp.name) / "atlas.sqlite3")

    def tearDown(self):
        self._tmp.cleanup()


class AstScanDunderTests(unittest.TestCase):
    def test_blocks_dunder_equivalents_of_forbidden_builtins(self):
        self.assertTrue(ast_scan("object.__setattr__(x, 'y', 1)"))
        self.assertTrue(ast_scan("x.__delattr__('y')"))
        self.assertTrue(ast_scan("x.__getattr__('y')"))
        self.assertTrue(ast_scan("t.__base__"))

    def test_legit_dunder_definition_still_clean(self):
        self.assertEqual(ast_scan("class A:\n    def __init__(self):\n        self.x = 1\n"), [])


class PromptbreederRollbackTests(_StoreCase):
    def tearDown(self):
        super().tearDown()
        os.environ.pop("NEXUS_MAESTRO_APPROVAL_SECRET", None)

    def test_rollback_first_application_returns_to_default(self):
        os.environ["NEXUS_MAESTRO_APPROVAL_SECRET"] = "seg"
        self.assertEqual(pb.get_prompt(self.store, "system", "DEFAULT"), "DEFAULT")  # sem override
        self.assertTrue(pb.apply_variant(self.store, "system", "VARIANTE NOVA", approval_tok="seg"))
        self.assertEqual(pb.get_prompt(self.store, "system", "DEFAULT"), "VARIANTE NOVA")
        # Rollback da PRIMEIRA aplicação (previous era vazio) volta pro default de fábrica.
        self.assertTrue(pb.rollback_variant(self.store, "system", default="DEFAULT"))
        self.assertEqual(pb.get_prompt(self.store, "system", "DEFAULT"), "DEFAULT")

    def test_rollback_without_apply_returns_false(self):
        self.assertFalse(pb.rollback_variant(self.store, "system", default="DEFAULT"))

    def test_apply_rejects_too_long_variant(self):
        os.environ["NEXUS_MAESTRO_APPROVAL_SECRET"] = "seg"
        self.assertFalse(pb.apply_variant(self.store, "system", "X" * 7000, approval_tok="seg"))
        self.assertEqual(pb.get_prompt(self.store, "system", "D"), "D")  # não aplicou nada


class SoftMassCB3Tests(_StoreCase):
    def _seed_notes(self, n):
        con = sqlite3.connect(self.store.db_path)
        for i in range(n):
            con.execute(
                "INSERT INTO graph_nodes (id,type,key,label,color,shape,created_at,updated_at,properties_json) "
                "VALUES (?,?,?,?,'#fff','sphere','t','t','{}')",
                (f"note:n{i}", "note", f"n{i}", f"nota {i}"),
            )
        con.commit()
        con.close()

    def test_mass_soft_archive_escalates_to_critico(self):
        self._seed_notes(30)
        deleted = [("note", f"n{i}") for i in range(30)]
        diff = self.store.apply_mutations(deleted=deleted, soft_delete=True, source="cron")
        self.assertEqual(len(diff["applied"]["archived"]), 30)
        self.assertEqual(diff["criticality"], "critico")  # CB-3: massa soft vira crítico

    def test_small_soft_batch_stays_routine(self):
        self._seed_notes(3)
        deleted = [("note", f"n{i}") for i in range(3)]
        diff = self.store.apply_mutations(deleted=deleted, soft_delete=True, source="cron")
        self.assertNotEqual(diff["criticality"], "critico")


class SmalltalkTests(unittest.TestCase):
    def test_casual_prefix_plus_substantive_is_not_smalltalk(self):
        self.assertFalse(looks_smalltalk("Blz, mas preciso fechar o contrato até sexta com as cláusulas revisadas"))

    def test_short_greeting_is_smalltalk(self):
        self.assertTrue(looks_smalltalk("blz"))
        self.assertTrue(looks_smalltalk("bom dia"))


class EchoSegregationTests(_StoreCase):
    def test_promote_refuses_non_echo_observation(self):
        oid = self.store.add_self_observation(kind="reflexion", observation="não é echo")
        self.assertFalse(echo.promote_hindsight(self.store, oid, rafa_confirmed=True))
        self.assertEqual(self.store.recent_self_observations()[0]["corroborated"], 0)


class PromptbreederWiringTests(_StoreCase):
    def tearDown(self):
        super().tearDown()
        for k in ("NEXUS_PROMPTBREEDER_ENABLED", "NEXUS_MAESTRO_APPROVAL_SECRET"):
            os.environ.pop(k, None)

    def test_evolved_persona_used_when_on(self):
        os.environ["NEXUS_PROMPTBREEDER_ENABLED"] = "true"
        self.store.set_setting("prompt.system_persona", "PERSONA EVOLUIDA MARKER")
        sp = build_system_prompt(self.store)
        self.assertIn("PERSONA EVOLUIDA MARKER", sp)
        self.assertIn("Responda SOMENTE com um objeto JSON", sp)  # contrato de saída fixo continua

    def test_default_persona_when_off(self):
        os.environ.pop("NEXUS_PROMPTBREEDER_ENABLED", None)
        self.store.set_setting("prompt.system_persona", "NAO DEVE APARECER")
        sp = build_system_prompt(self.store)
        self.assertNotIn("NAO DEVE APARECER", sp)
        self.assertEqual(sp, f"{PERSONA}\n\n{sp.split(chr(10) + chr(10), 1)[1]}")  # persona de fábrica

    def test_no_store_uses_factory_persona(self):
        self.assertIn(PERSONA, build_system_prompt(None))

    def test_prompt_approval_applies_and_reject_discards(self):
        os.environ["NEXUS_MAESTRO_APPROVAL_SECRET"] = "seg"
        self.store.set_setting("prompt.system_persona.proposed", "NOVA PERSONA")
        msg = approvals.handle_prompt_action(self.store, "ok", "system_persona", "seg")
        self.assertIn("✅", msg)
        self.assertEqual(self.store.get_setting("prompt.system_persona", ""), "NOVA PERSONA")
        # recusar: descarta a proposta staged
        self.store.set_setting("prompt.system_persona.proposed", "OUTRA")
        approvals.handle_prompt_action(self.store, "no", "system_persona", None)
        self.assertEqual(self.store.get_setting("prompt.system_persona.proposed", ""), "")


class IntegrityImmutableTests(unittest.TestCase):
    def test_config_is_immutable(self):
        self.assertTrue(integrity.is_immutable("rsi/config.py"))

    def test_baseline_persist_and_load_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = MemoryAtlasStore(Path(tmp) / "a.sqlite3")
            self.assertIsNone(integrity.load_baseline(store))
            frozen = integrity.persist_baseline(store)
            self.assertEqual(integrity.load_baseline(store), frozen)


if __name__ == "__main__":
    unittest.main()
