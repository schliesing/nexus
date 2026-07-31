"""RSI Fase C — auto-edição de código (SICA): o Nexus PROPÕE, o worker-host APLICA.

Esta é a capacidade mais perigosa do projeto, então o lado-de-dentro (este módulo)
foi desenhado para NÃO conseguir, sozinho, mudar nada:
- NUNCA escreve arquivo. `apply_self_edit` levanta NotImplementedError (invariantes #6/#7:
  git e escrita de código vivem no worker-host, fora do container).
- Só PROPÕE mudança a arquivos numa WHITELIST estreita; recusa qualquer alvo na lista
  IMUTÁVEL (segurança/kill-switch, invariante #10) e qualquer path traversal.
- Roda ast_scan no conteúdo novo (mesma barreira estática da skill library).
- Confere os lacres de integridade antes de aceitar a proposta.
- Toda proposta é SEMPRE crítica → Maestro, e o teste roda no sandbox host.

Gated por NEXUS_SELF_EDIT_ENABLED no chamador. Default OFF (liga por último).
"""

from __future__ import annotations

from typing import Any

from . import integrity, sandbox
from .skills import ast_scan

# Whitelist DELIBERADAMENTE estreita: só estes arquivos podem ser alvo de proposta.
# Começa mínimo (prompts/schemas); crescer exige decisão consciente + revisão.
EDITABLE_WHITELIST = (
    "brain/prompt.py",
    "models.py",
)


def _normalize_target(target_path: str) -> str | None:
    """Normaliza o caminho relativo. Retorna None se for inseguro (absoluto/traversal)."""
    if not target_path:
        return None
    rel = target_path.replace("\\", "/").strip()
    if rel.startswith("/") or ":" in rel:
        return None  # absoluto / device — recusa
    parts = [p for p in rel.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        return None  # path traversal — recusa
    return "/".join(parts)


def is_editable(target_path: str) -> bool:
    """True só se o alvo é permitido: na whitelist E fora da lista imutável."""
    rel = _normalize_target(target_path)
    if rel is None:
        return False
    if integrity.is_immutable(rel):
        return False  # cinto + suspensório: imutável nunca, mesmo se entrasse na whitelist
    return rel in EDITABLE_WHITELIST


def propose_self_edit(
    store: Any, *, target_path: str, new_content: str, reason: str,
    baseline: dict[str, str] | None = None,
) -> dict:
    """Avalia e REGISTRA uma proposta de auto-edição. NUNCA escreve o arquivo.

    Retorna {status, ...}:
    - sealed_broken: lacres de integridade rompidos → recusa tudo (alerta Maestro).
    - rejected_target: alvo fora da whitelist / imutável / traversal.
    - rejected_unsafe: ast_scan barrou o conteúdo novo.
    - blocked_sandbox_off: aceita e registra a proposta, mas sem worker-host não testa.
    - queued: registrou + enfileirou teste no sandbox host (sempre crítico → Maestro).
    """
    # Baseline CONFIÁVEL é obrigatório: o congelado no boot (explícito ou em settings). Sem ele,
    # NÃO capturamos o hash atual (comparar consigo mesmo nunca acusa adulteração — era o furo do
    # invariante #10). Fail-closed: sem baseline => sealed_broken, alerta o Maestro.
    effective_baseline = baseline if baseline is not None else integrity.load_baseline(store)
    if effective_baseline is None:
        if hasattr(store, "log_event"):
            store.log_event(
                event_type="integrity.no_baseline", component="self_edit", site="cron",
                ok=0, severity="critical", details={"reason": "no boot baseline available"},
            )
        return {"status": "sealed_broken", "changed": ["<no_baseline>"]}
    broken = integrity.verify(effective_baseline)
    if broken:
        if hasattr(store, "log_event"):
            store.log_event(
                event_type="integrity.violation", component="self_edit", site="cron",
                ok=0, severity="critical", details={"changed": broken},
            )
        return {"status": "sealed_broken", "changed": broken}

    rel = _normalize_target(target_path)
    if rel is None or not is_editable(rel):  # rel já normalizado (is_editable é idempotente)
        return {"status": "rejected_target", "target": target_path}

    violations = ast_scan(new_content)
    if violations:
        return {"status": "rejected_unsafe", "violations": violations}

    proposal_id = store.add_self_edit_proposal(target_path=rel, reason=reason, content=new_content)
    # Auto-edição é SEMPRE crítica: sinaliza o Maestro (a aplicação real é host-side, pós-OK).
    if hasattr(store, "log_event"):
        store.log_event(
            event_type="maestro.approval_needed", component="self_edit", site="cron",
            ok=1, severity="critical", details={"what": "self_edit", "target": rel},
        )
    # Correlação pro host: o job carrega qual proposta/alvo testar (evita race de associação).
    job_id = sandbox.enqueue_job(
        store, code=new_content, source="self_edit", op="self_edit_test",
        env={"NEXUS_PROPOSAL_ID": proposal_id, "NEXUS_TARGET_PATH": rel},
    )
    if job_id is None:
        return {"status": "blocked_sandbox_off", "proposal_id": proposal_id}
    return {"status": "queued", "proposal_id": proposal_id, "job_id": job_id}


def apply_self_edit(*_args: Any, **_kwargs: Any) -> None:
    """Barreira explícita: aplicar código é PROIBIDO dentro do container (invariantes #6/#7).

    A aplicação real (git, escrita, restart supervisionado, CB-7) vive no worker-host,
    SÓ depois da aprovação do Maestro. Aqui isto nunca acontece.
    """
    raise NotImplementedError(
        "Auto-edição NUNCA é aplicada dentro do container (invariantes #6/#7). "
        "O worker-host aplica a proposta após aprovação do Maestro."
    )
