"""RSI Fase 0 — snapshots de banco (rollback) e sua integração com apply_mutations."""

import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

from nexus_core.memory_atlas import MemoryAtlasStore
from nexus_core.rsi import snapshots


def _seed_node(store, node_type, key, label="x"):
    with store._connect() as c:
        c.execute(
            "INSERT INTO graph_nodes (id, type, key, label, color, shape, created_at, updated_at, "
            "properties_json, protected, archived) VALUES (?,?,?,?,?,?,?,?,?,0,0)",
            (f"{node_type}:{key}", node_type, key, label, "#fff", "sphere", "t0", "t0", "{}"),
        )


def _node_exists(store, ref):
    with store._connect() as c:
        return c.execute("SELECT 1 FROM graph_nodes WHERE id = ?", (ref,)).fetchone() is not None


class SnapshotPrimitiveTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db = Path(self._tmp.name) / "atlas.sqlite3"
        self.store = MemoryAtlasStore(self.db)

    def tearDown(self):
        self._tmp.cleanup()

    def test_snapshot_creates_consistent_copy(self):
        _seed_node(self.store, "concept", "x", label="importante")
        res = snapshots.snapshot_db(self.db, label="teste")
        self.assertTrue(res["ok"], res)
        self.assertTrue(Path(res["path"]).exists())
        # o snapshot é um banco válido e contém o nó
        c = sqlite3.connect(res["path"])
        row = c.execute("SELECT label FROM graph_nodes WHERE id = 'concept:x'").fetchone()
        c.close()
        self.assertEqual(row[0], "importante")

    def test_snapshot_refused_when_disk_low(self):
        res = snapshots.snapshot_db(self.db, min_free_pct=101)  # limiar impossível
        self.assertFalse(res["ok"])
        self.assertEqual(res["reason"], "low_disk")

    def test_snapshot_db_missing(self):
        res = snapshots.snapshot_db(Path(self._tmp.name) / "nao-existe.sqlite3")
        self.assertFalse(res["ok"])
        self.assertEqual(res["reason"], "db_missing")

    def test_restore_roundtrip(self):
        _seed_node(self.store, "concept", "keep")
        snap = snapshots.snapshot_db(self.db, label="antes")
        # destrói o nó (snapshot manual já tirado; aqui desligado para isolar)
        self.store.apply_mutations(deleted=[("concept", "keep")], approval_tok="t", snapshot=False)
        self.assertFalse(_node_exists(self.store, "concept:keep"))
        # checkpoint TRUNCATE zera o -wal (em produção isto é feito com o processo parado)
        c = sqlite3.connect(self.db)
        c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        c.close()
        res = snapshots.restore_db(snap["path"], self.db)
        self.assertTrue(res["ok"], res)
        restored = MemoryAtlasStore(self.db)
        self.assertTrue(_node_exists(restored, "concept:keep"))

    def test_restore_refused_when_wal_alive(self):
        snap = snapshots.snapshot_db(self.db, label="x")
        wal = self.db.with_name(self.db.name + "-wal")
        wal.write_bytes(b"pending-writes")  # simula -wal vivo
        res = snapshots.restore_db(snap["path"], self.db)
        self.assertFalse(res["ok"])
        self.assertEqual(res["reason"], "wal_alive")

    def test_prune_keeps_protected_and_recent(self):
        snap_dir = Path(self._tmp.name) / "snaps"
        snap_dir.mkdir()
        names = ["20260101T000000-v0-baseline.sqlite3", "old1.sqlite3", "old2.sqlite3", "new1.sqlite3"]
        for i, name in enumerate(names):
            p = snap_dir / name
            p.write_bytes(b"x")
            os.utime(p, (1000 + i, 1000 + i))  # new1 é o mais novo (i=3)
        # mantém 1 mais novo + protegidos; keep_days=0 (nada "recente" por tempo)
        res = snapshots.prune(snap_dir, keep_count=1, keep_days=0, protected=("v0-baseline",),
                              now_ts=10_000_000)
        self.assertIn("new1.sqlite3", res["kept"])
        self.assertIn("20260101T000000-v0-baseline.sqlite3", res["kept"])  # protegido
        self.assertIn("old1.sqlite3", res["deleted"])
        self.assertIn("old2.sqlite3", res["deleted"])


class SnapshotIntegrationTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db = Path(self._tmp.name) / "atlas.sqlite3"
        self.store = MemoryAtlasStore(self.db)

    def tearDown(self):
        self._tmp.cleanup()

    def test_hard_delete_takes_snapshot_when_enabled(self):
        _seed_node(self.store, "concept", "x")
        diff = self.store.apply_mutations(deleted=[("concept", "x")], approval_tok="t", snapshot=True)
        self.assertTrue(diff["snapshot"]["ok"], diff)
        self.assertFalse(_node_exists(self.store, "concept:x"))
        self.assertTrue(snapshots.list_snapshots(snapshots.default_snapshot_dir(self.db)))

    def test_low_disk_blocks_hard_delete(self):
        _seed_node(self.store, "concept", "x")
        old = os.environ.get("NEXUS_DISK_MIN_FREE_PCT")
        os.environ["NEXUS_DISK_MIN_FREE_PCT"] = "101"  # força CB-6
        try:
            diff = self.store.apply_mutations(deleted=[("concept", "x")], approval_tok="t", snapshot=True)
        finally:
            if old is None:
                os.environ.pop("NEXUS_DISK_MIN_FREE_PCT", None)
            else:
                os.environ["NEXUS_DISK_MIN_FREE_PCT"] = old
        self.assertFalse(diff["snapshot"]["ok"])
        self.assertTrue(_node_exists(self.store, "concept:x"))  # NÃO destruído sem rede
        self.assertEqual(diff["refused"][0]["reason"], "no_snapshot")

    def test_soft_delete_skips_snapshot(self):
        _seed_node(self.store, "concept", "dup")
        _seed_node(self.store, "concept", "canon")
        diff = self.store.apply_mutations(
            merges=[("concept", "dup", "concept", "canon")], source="cron", soft_delete=True, snapshot=True
        )
        self.assertNotIn("snapshot", diff)  # soft é reversível, não tira snapshot


if __name__ == "__main__":
    unittest.main()
