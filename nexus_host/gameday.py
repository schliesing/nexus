"""Game-day de rollback — prova que o rollback FUNCIONA antes de armar o auto-apply.

"Rollback não testado = rollback que não funciona" (blueprint 5). Exercita, de mentira:
1. restore_code: snapshot → escreve marcador num arquivo whitelisted → restaura → sumiu.
2. restore_db: cria DB temp → snapshot → altera → restaura → valor volta.
3. sandbox: a suíte passa; e um edit QUEBRADO é PEGO (sandbox falha, como deve).

Não toca o banco vivo nem deixa alteração no repo. Roda: `python3 -m nexus_host.gameday`.
"""

from __future__ import annotations

import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from nexus_host import codeops, config, sandbox  # noqa: E402


def prove_code_rollback() -> dict:
    rel = "brain/prompt.py"
    path = config.REPO / config.CORE_REL / rel
    original = path.read_text(encoding="utf-8")
    snap = codeops.snapshot_code("gameday")
    try:
        path.write_text(original + "\n# GAMEDAY-MARKER (temporário)\n", encoding="utf-8")
        applied = "GAMEDAY-MARKER" in path.read_text(encoding="utf-8")
        codeops.restore_file(rel, snap["sha"])
        restored_clean = "GAMEDAY-MARKER" not in path.read_text(encoding="utf-8")
    finally:
        # Garantia dupla: se algo falhou no meio, restaura o conteúdo original de qualquer jeito.
        if "GAMEDAY-MARKER" in path.read_text(encoding="utf-8"):
            path.write_text(original, encoding="utf-8")
    return {"ok": applied and restored_clean, "applied": applied, "restored_clean": restored_clean}


def prove_db_rollback() -> dict:
    from nexus_core.rsi import snapshots

    tmp = Path(tempfile.mkdtemp(prefix="nexus-gameday-"))
    try:
        db = tmp / "t.sqlite3"
        con = sqlite3.connect(db)
        con.execute("CREATE TABLE x (v TEXT)")
        con.execute("INSERT INTO x VALUES ('antes')")
        con.commit()
        con.close()
        snap = snapshots.snapshot_db(str(db), snapshot_dir=str(tmp / "snaps"), label="gameday")
        if not snap["ok"]:
            return {"ok": False, "reason": snap.get("reason")}
        con = sqlite3.connect(db)
        con.execute("UPDATE x SET v='depois'")
        con.commit()
        con.close()
        res = snapshots.restore_db(snap["path"], str(db))
        con = sqlite3.connect(db)
        value = con.execute("SELECT v FROM x").fetchone()[0]
        con.close()
        return {"ok": res.get("ok") and value == "antes", "restore": res.get("ok"), "value": value}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def prove_sandbox() -> dict:
    good = sandbox.run_tests()  # suíte atual deve PASSAR isolada (--network none)
    broken = sandbox.run_tests(target_rel="models.py", content="def (:\n    pass\n")  # sintaxe inválida
    return {
        "ok": good["ok"] and not broken["ok"],
        "suite_passes": good["ok"],
        "broken_edit_caught": not broken["ok"],
        "suite_tail": good["tail"],
    }


def main() -> int:
    print("=== GAME-DAY DE ROLLBACK ===", flush=True)
    code = prove_code_rollback()
    print(f"[1] restore_code: {'✅' if code['ok'] else '❌'} {code}", flush=True)
    db = prove_db_rollback()
    print(f"[2] restore_db:   {'✅' if db['ok'] else '❌'} {db}", flush=True)
    sb = prove_sandbox()
    print(f"[3] sandbox:      {'✅' if sb['ok'] else '❌'} suite={sb['suite_passes']} broken_caught={sb['broken_edit_caught']}", flush=True)
    all_ok = code["ok"] and db["ok"] and sb["ok"]
    print(f"=== RESULTADO: {'✅ ROLLBACK PROVADO' if all_ok else '❌ FALHOU — NÃO ARMAR'} ===", flush=True)
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
