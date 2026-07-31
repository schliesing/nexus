"""RSI Fase 0 — salvaguardas de mutação reversível em apply_mutations.

Estes testes blindam os invariantes #3 e #12 do blueprint:
- mutação atômica, nunca descarta aresta em silêncio;
- nó protegido (identidade do Rafa) e operações em massa exigem approval_tok;
- cron arquiva (soft-delete) em vez de apagar — reversível;
- tudo deixa rastro em mutations_log.
"""

import os
import tempfile
import unittest
from pathlib import Path

from nexus_core.memory_atlas import MemoryAtlasStore


def _seed_node(store, node_type, key, label="x", protected=0, archived=0):
    node_id = f"{node_type}:{key}"
    with store._connect() as c:
        c.execute(
            "INSERT INTO graph_nodes (id, type, key, label, color, shape, created_at, updated_at, "
            "properties_json, protected, archived) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (node_id, node_type, key, label, "#fff", "sphere", "t0", "t0", "{}", protected, archived),
        )
    return node_id


def _seed_edge(store, source_ref, relation, target_ref, strength=0.5):
    with store._connect() as c:
        c.execute(
            "INSERT INTO graph_edges (id, source_id, target_id, relation, strength, created_at) "
            "VALUES (?,?,?,?,?,?)",
            (f"{source_ref}->{relation}->{target_ref}", source_ref, target_ref, relation, strength, "t0"),
        )


def _node_alive(store, ref):
    with store._connect() as c:
        row = c.execute("SELECT archived FROM graph_nodes WHERE id = ?", (ref,)).fetchone()
    return row is not None and row["archived"] == 0


def _node_exists(store, ref):
    with store._connect() as c:
        return c.execute("SELECT 1 FROM graph_nodes WHERE id = ?", (ref,)).fetchone() is not None


def _edges(store):
    with store._connect() as c:
        return [
            (r["source_id"], r["relation"], r["target_id"], r["strength"])
            for r in c.execute("SELECT source_id, relation, target_id, strength FROM graph_edges").fetchall()
        ]


def _mutation_log(store):
    with store._connect() as c:
        return [dict(r) for r in c.execute("SELECT op, ref, status FROM mutations_log ORDER BY rowid").fetchall()]


class ApplyMutationsSafeguardTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.store = MemoryAtlasStore(Path(self._tmp.name) / "atlas.sqlite3")
        # approval_tok agora é HMAC fail-closed: o token de teste só destrava com o
        # segredo configurado no ambiente (espelha o gate da Fase B/promptbreeder).
        os.environ["NEXUS_MAESTRO_APPROVAL_SECRET"] = "maestro-ok"

    def tearDown(self):
        self._tmp.cleanup()
        os.environ.pop("NEXUS_MAESTRO_APPROVAL_SECRET", None)

    # --- migração de aresta: nunca descarta em silêncio ---------------------

    def test_merge_migrates_edges_to_target(self):
        _seed_node(self.store, "concept", "a")
        _seed_node(self.store, "concept", "b")
        _seed_node(self.store, "concept", "c")
        _seed_edge(self.store, "concept:a", "relates_to", "concept:c", 0.5)

        diff = self.store.apply_mutations(merges=[("concept", "a", "concept", "b")])

        self.assertFalse(_node_exists(self.store, "concept:a"))
        self.assertIn(("concept:b", "relates_to", "concept:c", 0.5), _edges(self.store))
        self.assertEqual(diff["edges"]["migrated"], 1)

    def test_merge_collision_fuses_strength_not_silent_drop(self):
        # a->rel->c (0.5) e b->rel->c (0.9). Ao fundir a em b, a aresta colide:
        # deve FUNDIR mantendo a maior força (0.9), nunca sumir calada.
        _seed_node(self.store, "concept", "a")
        _seed_node(self.store, "concept", "b")
        _seed_node(self.store, "concept", "c")
        _seed_edge(self.store, "concept:a", "rel", "concept:c", 0.5)
        _seed_edge(self.store, "concept:b", "rel", "concept:c", 0.9)

        diff = self.store.apply_mutations(merges=[("concept", "a", "concept", "b")])

        edges = _edges(self.store)
        self.assertEqual(len(edges), 1)  # uma só, não duas nem zero
        self.assertEqual(edges[0], ("concept:b", "rel", "concept:c", 0.9))
        self.assertEqual(diff["edges"]["merged"], 1)
        self.assertEqual(diff["edges"]["migrated"], 0)

    def test_merge_direct_edge_becomes_selfloop_and_is_dropped_counted(self):
        _seed_node(self.store, "concept", "a")
        _seed_node(self.store, "concept", "b")
        _seed_edge(self.store, "concept:a", "rel", "concept:b", 0.5)  # vira b->b ao fundir

        diff = self.store.apply_mutations(merges=[("concept", "a", "concept", "b")])

        self.assertEqual(_edges(self.store), [])
        self.assertEqual(diff["edges"]["selfloop_dropped"], 1)

    # --- proteção de identidade (invariante #12) ----------------------------

    def test_protected_node_not_deletable_without_token(self):
        _seed_node(self.store, "person", "rafael", protected=1)

        diff = self.store.apply_mutations(deleted=[("person", "rafael")])

        self.assertTrue(_node_exists(self.store, "person:rafael"))
        self.assertEqual(diff["applied"]["deleted"], [])
        self.assertEqual(diff["refused"][0]["reason"], "protected")

    def test_protected_node_deletable_with_token(self):
        _seed_node(self.store, "person", "rafael", protected=1)

        diff = self.store.apply_mutations(deleted=[("person", "rafael")], approval_tok="maestro-ok")

        self.assertFalse(_node_exists(self.store, "person:rafael"))
        self.assertIn("person:rafael", diff["applied"]["deleted"])

    # --- gate de massa ------------------------------------------------------

    def test_mass_hard_delete_without_token_is_refused_in_block(self):
        for i in range(5):
            _seed_node(self.store, "concept", f"n{i}")
        targets = [("concept", f"n{i}") for i in range(5)]

        diff = self.store.apply_mutations(deleted=targets)

        self.assertEqual(diff["applied"]["deleted"], [])
        for i in range(5):
            self.assertTrue(_node_exists(self.store, f"concept:n{i}"))
        self.assertTrue(all(r["reason"] == "mass_without_token" for r in diff["refused"]))

    def test_mass_hard_delete_with_token_applies(self):
        for i in range(5):
            _seed_node(self.store, "concept", f"n{i}")
        targets = [("concept", f"n{i}") for i in range(5)]

        diff = self.store.apply_mutations(deleted=targets, approval_tok="maestro-ok")

        self.assertEqual(len(diff["applied"]["deleted"]), 5)
        for i in range(5):
            self.assertFalse(_node_exists(self.store, f"concept:n{i}"))

    def test_completed_applies_even_when_destructive_refused(self):
        _seed_node(self.store, "task", "t1", label="tarefa")
        for i in range(5):
            _seed_node(self.store, "concept", f"n{i}")
        targets = [("concept", f"n{i}") for i in range(5)]

        diff = self.store.apply_mutations(completed=[("task", "t1")], deleted=targets)

        self.assertIn("task:t1", diff["applied"]["completed"])
        self.assertEqual(diff["applied"]["deleted"], [])  # massa recusada
        items = {i["key"]: i for i in self.store.editable_items()}
        self.assertEqual(items["task:t1"]["status"], "done")

    # --- soft-delete reversível (cron) --------------------------------------

    def test_soft_delete_archives_hides_but_keeps_row(self):
        _seed_node(self.store, "concept", "dup")
        _seed_node(self.store, "concept", "canon")

        diff = self.store.apply_mutations(
            merges=[("concept", "dup", "concept", "canon")], source="cron", soft_delete=True
        )

        self.assertTrue(_node_exists(self.store, "concept:dup"))  # ainda no banco (reversível)
        self.assertFalse(_node_alive(self.store, "concept:dup"))  # mas arquivado
        self.assertNotIn("concept:dup", self.store.node_refs())
        self.assertIn("concept:canon", self.store.node_refs())
        self.assertEqual(len(diff["applied"]["merged"]), 1)

    def test_cron_soft_merge_over_mass_limit_is_allowed(self):
        # cron pode consolidar muitas duplicatas (soft é reversível, não bate no gate de massa)
        for i in range(6):
            _seed_node(self.store, "concept", f"dup{i}")
        _seed_node(self.store, "concept", "canon")
        merges = [("concept", f"dup{i}", "concept", "canon") for i in range(6)]

        diff = self.store.apply_mutations(merges=merges, source="cron", soft_delete=True)

        self.assertEqual(len(diff["applied"]["merged"]), 6)
        self.assertEqual(diff["refused"], [])

    # --- trilha + atomicidade ----------------------------------------------

    def test_mutations_log_records_applied_and_refused(self):
        _seed_node(self.store, "person", "rafael", protected=1)
        _seed_node(self.store, "concept", "x")
        self.store.apply_mutations(deleted=[("person", "rafael"), ("concept", "x")])

        log = _mutation_log(self.store)
        statuses = {(r["op"], r["status"]) for r in log}
        self.assertIn(("delete", "refused_protected"), statuses)
        self.assertIn(("deleted", "applied"), statuses)

    def test_merge_into_missing_target_is_refused_no_ghost_edges(self):
        # H1: fundir A em B quando B não existe não pode destruir A nem criar aresta-fantasma
        _seed_node(self.store, "concept", "a")
        _seed_node(self.store, "concept", "c")
        _seed_edge(self.store, "concept:a", "rel", "concept:c", 0.5)

        diff = self.store.apply_mutations(merges=[("concept", "a", "concept", "ghost-b")])

        self.assertTrue(_node_exists(self.store, "concept:a"))  # não destruído
        self.assertEqual(_edges(self.store), [("concept:a", "rel", "concept:c", 0.5)])  # nada de fantasma
        self.assertEqual(diff["applied"]["merged"], [])
        self.assertEqual(diff["refused"][0]["reason"], "into_not_found")

    def test_merge_into_protected_node_refused_without_token(self):
        # H2: absorver um nó-lixo PARA DENTRO da identidade do Rafa exige token
        _seed_node(self.store, "person", "rafael", protected=1)
        _seed_node(self.store, "concept", "spam")

        diff = self.store.apply_mutations(merges=[("concept", "spam", "person", "rafael")])

        self.assertTrue(_node_exists(self.store, "concept:spam"))  # lixo não absorvido
        self.assertEqual(diff["applied"]["merged"], [])
        self.assertEqual(diff["refused"][0]["reason"], "protected")

    def test_merge_into_protected_node_allowed_with_token(self):
        _seed_node(self.store, "person", "rafael", protected=1)
        _seed_node(self.store, "concept", "spam")

        diff = self.store.apply_mutations(
            merges=[("concept", "spam", "person", "rafael")], approval_tok="maestro-ok"
        )

        self.assertFalse(_node_exists(self.store, "concept:spam"))
        self.assertEqual(len(diff["applied"]["merged"]), 1)

    def test_archived_node_edges_do_not_inflate_degree(self):
        # M3: soft-delete simples arquiva o nó mas deixa a aresta pendurada; o vizinho vivo
        # NÃO pode contar essa aresta como grau, senão nunca é marcado SOLTO e nunca religa.
        _seed_node(self.store, "concept", "alive")
        _seed_node(self.store, "concept", "victim")
        _seed_edge(self.store, "concept:alive", "rel", "concept:victim", 0.5)
        self.store.apply_mutations(
            deleted=[("concept", "victim")], source="cron", soft_delete=True
        )

        snap = {n["ref"]: n["degree"] for n in self.store.consolidation_snapshot()}
        self.assertNotIn("concept:victim", snap)  # arquivado: fora do snapshot
        self.assertEqual(snap["concept:alive"], 0)  # ficou SOLTO (aresta para nó morto não conta)

    def test_token_not_stored_plaintext_in_log(self):
        # M1: o token de aprovação nunca fica em texto puro no mutations_log
        _seed_node(self.store, "person", "rafael", protected=1)
        self.store.apply_mutations(deleted=[("person", "rafael")], approval_tok="maestro-ok")

        with self.store._connect() as c:
            toks = [r["approval_tok"] for r in c.execute("SELECT approval_tok FROM mutations_log").fetchall()]
        self.assertTrue(any(t and t.startswith("sha256:") for t in toks))
        self.assertNotIn("maestro-ok", toks)

    # --- gate HMAC: token errado / fail-closed não autoriza -----------------

    def test_protected_node_wrong_token_refused(self):
        # Truthiness não basta: token que não casa com o segredo NÃO destrava proteção.
        _seed_node(self.store, "person", "rafael", protected=1)

        diff = self.store.apply_mutations(deleted=[("person", "rafael")], approval_tok="chute-errado")

        self.assertTrue(_node_exists(self.store, "person:rafael"))
        self.assertEqual(diff["applied"]["deleted"], [])
        self.assertEqual(diff["refused"][0]["reason"], "protected")

    def test_mass_hard_delete_wrong_token_refused(self):
        # Massa com token inválido continua recusada em bloco (gate HMAC, não truthiness).
        for i in range(5):
            _seed_node(self.store, "concept", f"n{i}")
        targets = [("concept", f"n{i}") for i in range(5)]

        diff = self.store.apply_mutations(deleted=targets, approval_tok="chute-errado")

        self.assertEqual(diff["applied"]["deleted"], [])
        for i in range(5):
            self.assertTrue(_node_exists(self.store, f"concept:n{i}"))
        self.assertTrue(all(r["reason"] == "mass_without_token" for r in diff["refused"]))

    def test_fail_closed_without_secret_configured(self):
        # Sem NEXUS_MAESTRO_APPROVAL_SECRET no ambiente, NENHUM token autoriza (fail-closed).
        os.environ.pop("NEXUS_MAESTRO_APPROVAL_SECRET", None)
        _seed_node(self.store, "person", "rafael", protected=1)

        diff = self.store.apply_mutations(deleted=[("person", "rafael")], approval_tok="maestro-ok")

        self.assertTrue(_node_exists(self.store, "person:rafael"))
        self.assertEqual(diff["refused"][0]["reason"], "protected")

    def test_nonexistent_target_is_noop_not_crash(self):
        diff = self.store.apply_mutations(
            completed=[("task", "ghost")],
            deleted=[("concept", "ghost")],
            merges=[("concept", "ghost", "concept", "also-ghost")],
        )
        self.assertEqual(diff["applied"]["completed"], [])
        self.assertEqual(diff["applied"]["deleted"], [])
        self.assertNotIn("error", diff)


if __name__ == "__main__":
    unittest.main()
