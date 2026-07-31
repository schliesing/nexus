"""Aplicação de auto-edição (Fase C) — a capacidade mais perigosa, com todas as travas.

Fluxo (só para proposta APROVADA pelo Maestro):
1. Re-verifica no host (guard): caminho/whitelist/imutável/ast_scan/hash. Falhou => recusa.
2. Testa no SANDBOX (--network none) COM o conteúdo proposto aplicado. Falhou => não aplica.
3. Se DESARMADO (apply_enabled=false): para aqui, registra "dry-run OK" (não escreve, não reinicia).
4. Se ARMADO: snapshot de código (git tag) → escreve o arquivo → rebuild+restart → health-check.
   - Saudável => 'applied'.
   - NÃO saudável (CB-7) => restaura o snapshot → rebuild+restart → 'rolled_back' + alerta crítico.

Nunca escreve fora de nexus_core/, nunca toca imutável, nunca dá push. Fail-closed em toda ponta.
"""

from __future__ import annotations

from . import codeops, compose, config, db, guard, health, sandbox


def process_self_edit(p: dict, *, armed: bool) -> dict:
    rel = p["target_path"]
    content = p["content"]

    reasons = guard.check_proposal(rel, content, p.get("content_hash"))
    if reasons:
        db.set_self_edit_status(p["id"], "rejected_host")
        db.host_event("self_edit.rejected_host", {"id": p["id"], "target": rel, "reasons": reasons},
                      ok=0, severity="critical")
        return {"status": "rejected_host", "reasons": reasons}

    sb = sandbox.run_tests(target_rel=rel, content=content)
    if not sb["ok"]:
        db.set_self_edit_status(p["id"], "sandbox_failed")
        db.host_event("self_edit.sandbox_failed", {"id": p["id"], "target": rel, "tail": sb["tail"]},
                      ok=0, severity="warning")
        return {"status": "sandbox_failed", "sandbox": sb}

    if not armed:
        db.host_event("self_edit.dry_run_ok", {"id": p["id"], "target": rel}, ok=1, severity="info")
        return {"status": "dry_run_validated"}

    # --- ARMADO: a partir daqui mexe no código vivo, com rollback garantido ---
    snap = codeops.snapshot_code(p["id"])
    codeops.write_file(rel, content)
    built = compose.rebuild_up()
    if built and health.healthy():
        db.set_self_edit_status(p["id"], "applied")
        db.host_event("self_edit.applied", {"id": p["id"], "target": rel, "snapshot": snap["tag"]},
                      ok=1, severity="warning")
        return {"status": "applied", "snapshot": snap}

    # CB-7: não voltou saudável => rollback automático pro snapshot.
    codeops.restore_file(rel, snap["sha"])
    compose.rebuild_up()
    healed = health.healthy()
    db.set_self_edit_status(p["id"], "rolled_back")
    db.host_event("self_edit.rolled_back",
                  {"id": p["id"], "target": rel, "snapshot": snap["tag"], "healed_after_rollback": healed},
                  ok=0, severity="critical")
    return {"status": "rolled_back", "healed": healed}
