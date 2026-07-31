"""Aprovações do Rafa por botão inline no Telegram (Onda 1).

Dois fluxos, ambos reversíveis e com o Rafa no comando:
- MERGE (`mrg`): a consolidação propõe fundir duplicatas; sem overseer, quem decide é o
  Rafa por botão. Aprovar aplica via `apply_mutations` com o token do Maestro
  (HMAC fail-closed) e SEMPRE soft_delete — a origem fica arquivada, nunca destruída.
- FAXINA (`stk`): tarefa parada há N dias vira pergunta "ainda vale?" com três saídas:
  concluí (não-destrutivo), arquivar (soft, reversível) ou manter (renova o prazo).

Este módulo é lógica PURA sobre o atlas — o poller só faz o I/O de Telegram. Assim dá
pra testar as decisões sem rede. callback_data cabe em 64 bytes: ids curtos (mprop-*)
e rowid do SQLite no lugar de refs longas.
"""

from __future__ import annotations

import os
from typing import Any

from ..security import validate_webhook_secret

CB_MERGE_PREFIX = "mrg"
CB_STALE_PREFIX = "stk"
CB_FEEDBACK_PREFIX = "fb"
CB_SELFEDIT_PREFIX = "sed"
CB_PROMPT_PREFIX = "pb"

_MERGE_ACTIONS = {"ok", "no"}
_STALE_ACTIONS = {"done", "arch", "keep"}
_FEEDBACK_ACTIONS = {"up", "down"}
_SELFEDIT_ACTIONS = {"ok", "no"}
_PROMPT_ACTIONS = {"ok", "no"}


def parse_callback(data: str) -> tuple[str, str, str] | None:
    """'mrg:ok:mprop-abc' -> ('mrg','ok','mprop-abc'); formato desconhecido -> None."""
    parts = (data or "").split(":", 2)
    if len(parts) != 3:
        return None
    kind, action, ident = (p.strip() for p in parts)
    if not ident:
        return None
    if kind == CB_MERGE_PREFIX and action in _MERGE_ACTIONS:
        return (kind, action, ident)
    if kind == CB_STALE_PREFIX and action in _STALE_ACTIONS:
        return (kind, action, ident)
    if kind == CB_FEEDBACK_PREFIX and action in _FEEDBACK_ACTIONS:
        return (kind, action, ident)
    if kind == CB_SELFEDIT_PREFIX and action in _SELFEDIT_ACTIONS:
        return (kind, action, ident)
    if kind == CB_PROMPT_PREFIX and action in _PROMPT_ACTIONS:
        return (kind, action, ident)
    return None


def prompt_variant_message(name: str, variant: str) -> tuple[str, dict]:
    """(texto, teclado) da aprovação de uma EVOLUÇÃO de prompt (promptbreeder). Mostra um preview
    da variante — só a persona muda; o contrato de saída fica fixo."""
    preview = (variant[:400] + " …") if len(variant) > 400 else variant
    text = (
        "🧬 O Nexus propôs uma EVOLUÇÃO do próprio prompt (persona), após detectar falhas na semana:\n\n"
        f"{preview}\n\n"
        "Aplicar troca só a persona (o contrato de saída JSON fica fixo) e é reversível. Aprovar?"
    )
    keyboard = {
        "inline_keyboard": [[
            {"text": "✅ Aplicar", "callback_data": f"{CB_PROMPT_PREFIX}:ok:{name}"},
            {"text": "❌ Descartar", "callback_data": f"{CB_PROMPT_PREFIX}:no:{name}"},
        ]]
    }
    return text, keyboard


def handle_prompt_action(atlas: Any, action: str, name: str, approval_tok: str | None) -> str:
    """Resolve a aprovação de uma variante de prompt. Aprovar exige token do Maestro (HMAC, dentro
    de apply_variant, fail-closed) e ativa a variante nas settings. Recusar descarta a proposta."""
    from ..rsi import promptbreeder as pb

    proposed = atlas.get_setting(f"prompt.{name}.proposed", "")
    if not proposed:
        return "Não há variante de prompt pendente (pode ter sido resolvida)."
    if action == "no":
        atlas.set_setting(f"prompt.{name}.proposed", "")
        return "❌ Evolução de prompt descartada. Sigo com o prompt atual."
    if not pb.apply_variant(atlas, name, proposed, approval_tok=approval_tok):
        return "⚠️ NEXUS_MAESTRO_APPROVAL_SECRET ausente/inválido — não apliquei a evolução (fail-closed)."
    return "✅ Prompt evoluído e ATIVO. Se você notar que piorei, é só mandar reverter — eu volto o anterior."


def self_edit_message(proposal: dict) -> tuple[str, dict]:
    """(texto, teclado) da APROVAÇÃO de auto-edição (Fase C). `proposal`: linha de
    self_edit_proposals. Só o rótulo/motivo/arquivo — o diff completo vai no log/host, nunca
    conteúdo cru de código no chat."""
    text = (
        "🤖 O Nexus PROPÔS uma auto-edição no próprio código:\n"
        f"• arquivo: {proposal['target_path']}\n"
        f"• motivo: {str(proposal.get('reason', ''))[:300]}\n"
        "Se aprovar, o worker-host testa no sandbox (sem rede), aplica com snapshot e faz "
        "rollback automático se o Nexus não voltar saudável. Aprovar?"
    )
    keyboard = {
        "inline_keyboard": [[
            {"text": "✅ Aprovar", "callback_data": f"{CB_SELFEDIT_PREFIX}:ok:{proposal['id']}"},
            {"text": "❌ Recusar", "callback_data": f"{CB_SELFEDIT_PREFIX}:no:{proposal['id']}"},
        ]]
    }
    return text, keyboard


def handle_self_edit_action(atlas: Any, action: str, proposal_id: str, approval_tok: str | None) -> str:
    """Resolve a aprovação de auto-edição. Aprovar exige token do Maestro (HMAC fail-closed) e só
    marca 'approved' — QUEM aplica é o worker-host (com sandbox + rollback). Recusar marca 'rejected'."""
    proposal = atlas.get_self_edit_proposal(proposal_id)
    if proposal is None:
        return "Proposta não encontrada — pode ser de uma versão antiga."
    if proposal["status"] != "pending":
        return f"Essa já foi resolvida ({proposal['status']})."
    if action == "no":
        atlas.set_self_edit_proposal_status(proposal_id, "rejected")
        return f"❌ Auto-edição recusada: {proposal['target_path']}. Não aplico."
    if not validate_webhook_secret(approval_tok, os.getenv("NEXUS_MAESTRO_APPROVAL_SECRET", "")):
        return "⚠️ NEXUS_MAESTRO_APPROVAL_SECRET ausente/ inválido — não autorizo auto-edição (fail-closed)."
    atlas.set_self_edit_proposal_status(proposal_id, "approved")
    return (
        f"✅ Auto-edição APROVADA: {proposal['target_path']}. O worker-host vai testar no sandbox e, "
        "se passar, aplicar com rollback automático. Você recebe o resultado."
    )


def feedback_keyboard(batch: str) -> dict:
    """Botões 👍/👎 pro Rafa avaliar uma mensagem proativa (vale pro batch inteiro de insights)."""
    return {
        "inline_keyboard": [[
            {"text": "👍 Útil", "callback_data": f"{CB_FEEDBACK_PREFIX}:up:{batch}"},
            {"text": "👎 Ruído", "callback_data": f"{CB_FEEDBACK_PREFIX}:down:{batch}"},
        ]]
    }


def handle_feedback_action(atlas: Any, action: str, batch: str) -> str:
    """Grava o 👍/👎 do Rafa sobre uma mensagem proativa; o cérebro usa isso p/ aprender O QUE
    dizer. Retorna o texto final (substitui a mensagem — some o teclado, fica o registro)."""
    n = atlas.set_proactive_feedback(batch, action)
    if not n:
        return "Não achei essa mensagem pra anotar o feedback (pode ser de uma versão antiga)."
    if action == "up":
        return "👍 Valeu — vou trazer mais desse tipo."
    return "👎 Anotado — vou pegar mais leve com esse tipo de aviso."


def merge_proposal_message(proposal: dict) -> tuple[str, dict]:
    """(texto, inline_keyboard) da pergunta de fusão. `proposal`: {id, from, into}."""
    text = (
        "🔀 Achei uma possível duplicata no grafo:\n"
        f"• {proposal['from']}\n"
        f"→ fundir dentro de: {proposal['into']}\n"
        "Fundir é reversível (a origem fica arquivada)."
    )
    keyboard = {
        "inline_keyboard": [[
            {"text": "✅ Fundir", "callback_data": f"{CB_MERGE_PREFIX}:ok:{proposal['id']}"},
            {"text": "❌ Manter separados", "callback_data": f"{CB_MERGE_PREFIX}:no:{proposal['id']}"},
        ]]
    }
    return text, keyboard


def stale_task_message(task: dict) -> tuple[str, dict]:
    """(texto, inline_keyboard) da pergunta de faxina. `task`: {rowid, label, since}."""
    text = f"• {task['label']}\n(parada desde {task['since']})"
    rid = task["rowid"]
    keyboard = {
        "inline_keyboard": [[
            {"text": "✅ Concluí", "callback_data": f"{CB_STALE_PREFIX}:done:{rid}"},
            {"text": "🗄️ Arquivar", "callback_data": f"{CB_STALE_PREFIX}:arch:{rid}"},
            {"text": "⏳ Mantém", "callback_data": f"{CB_STALE_PREFIX}:keep:{rid}"},
        ]]
    }
    return text, keyboard


def _split_ref(ref: str) -> tuple[str, str]:
    ref = (ref or "").strip()
    if ":" in ref:
        node_type, key = ref.split(":", 1)
        return node_type.strip(), key.strip()
    return "concept", ref


def handle_merge_action(atlas: Any, action: str, proposal_id: str, approval_tok: str | None) -> str:
    """Resolve uma proposta de merge. Retorna o texto final (substitui a mensagem dos botões)."""
    proposal = atlas.get_merge_proposal(proposal_id)
    if proposal is None:
        return "Proposta não encontrada — pode ter sido de uma versão antiga."
    if proposal["status"] != "pending":
        return f"Essa já foi resolvida ({proposal['status']})."

    if action == "no":
        atlas.set_merge_proposal_status(proposal_id, "rejected")
        return f"❌ Mantidos separados: {proposal['from_ref']} e {proposal['into_ref']}. Não pergunto de novo."

    if not approval_tok:
        # Fail-closed: sem o segredo do Maestro no ambiente, não há como autorizar merge.
        return "⚠️ NEXUS_MAESTRO_APPROVAL_SECRET ausente no ambiente — não consigo aplicar a fusão."

    from_type, from_key = _split_ref(proposal["from_ref"])
    into_type, into_key = _split_ref(proposal["into_ref"])
    diff = atlas.apply_mutations(
        merges=[(from_type, from_key, into_type, into_key)],
        source="rafa-telegram",
        soft_delete=True,  # aprovação por botão também é reversível: origem arquivada
        approval_tok=approval_tok,
    )
    applied = diff.get("applied", {}).get("merged", [])
    if applied:
        atlas.set_merge_proposal_status(proposal_id, "approved", detail=applied[0])
        edges = applied[0].get("edges_migrated", 0)
        return (
            f"✅ Fundido: {proposal['from_ref']} → {proposal['into_ref']} "
            f"({edges} ligações migradas; origem arquivada, reversível)."
        )
    refused = diff.get("refused") or []
    reason = (refused[0].get("reason") if refused else None) or diff.get("error") or "motivo desconhecido"
    atlas.set_merge_proposal_status(proposal_id, "failed", detail={"reason": reason})
    return f"⚠️ Não consegui fundir ({reason}). Proposta marcada como falha — pode voltar a ser sugerida."


def handle_stale_action(atlas: Any, action: str, rowid: str) -> str:
    """Resolve uma pergunta de faxina de tarefa. Retorna o texto final da mensagem."""
    try:
        node = atlas.node_by_rowid(int(rowid))
    except (TypeError, ValueError):
        node = None
    if node is None:
        return "Essa tarefa não existe mais no grafo."
    if node.get("archived"):
        return f"🗄️ {node['label']} — já estava arquivada."

    label = node["label"]
    if action == "keep":
        atlas.touch_node(node["id"])
        return f"⏳ Mantida: {label}. Volto a perguntar se ficar parada de novo."
    if action == "done":
        diff = atlas.apply_mutations(completed=[(node["type"], node["key"])], source="rafa-telegram")
        if diff.get("applied", {}).get("completed"):
            return f"✅ Concluída: {label}. Boa!"
        return f"⚠️ Não consegui marcar como concluída ({diff.get('error') or 'motivo desconhecido'})."
    # arch — soft delete: arquiva (reversível), nunca destrói.
    diff = atlas.apply_mutations(deleted=[(node["type"], node["key"])], source="rafa-telegram", soft_delete=True)
    if diff.get("applied", {}).get("archived"):
        return f"🗄️ Arquivada (reversível): {label}."
    refused = diff.get("refused") or []
    reason = (refused[0].get("reason") if refused else None) or diff.get("error") or "motivo desconhecido"
    return f"⚠️ Não consegui arquivar ({reason})."
