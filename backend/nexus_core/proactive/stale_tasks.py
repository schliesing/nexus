"""Faxina de tarefas paradas — RESOLVE sozinha, não terceiriza pro Rafa.

Feedback do Rafa (2026-07-17), após a primeira versão mandar 5 perguntas com botões:
"agora eu vou ter que organizar as ideias manualmente?" — organização é trabalho do
assistente. Esta versão cruza as tarefas paradas com a CONVERSA recente e decide por
evidência: concluir (ele disse que fez), arquivar (obsoleta/supersedida — soft,
reversível) ou manter. Depois manda UM resumo do que fez; pergunta, no máximo UMA
e só se destravar algo. Na dúvida, não mexe — nó errado é pior que nó parado.
"""

from __future__ import annotations

from datetime import datetime

from ..brain import BrainContext, NexusBrain

DIRECTIVE = (
    "FAXINA DE TAREFAS (rotina interna do Nexus — NÃO é o Rafa falando agora). "
    "Abaixo: tarefas ABERTAS paradas há mais de duas semanas + trechos recentes da conversa. "
    "Sua tarefa: RESOLVER você mesmo, por EVIDÊNCIA da conversa, tarefa a tarefa:\n"
    "- O Rafa disse que fez/resolveu (mesmo com outras palavras) => key em `complete`.\n"
    "- Supersedida por tarefa mais nova do MESMO assunto, ou tarefa-do-dia de um dia que já passou "
    "=> key em `delete` (vira ARQUIVO reversível, nada é destruído).\n"
    "- Sem evidência clara => NÃO inclua em lista nenhuma (fica como está).\n"
    "NUNCA invente conclusão: na dúvida, deixa aberta. Use SOMENTE as keys EXATAS listadas. "
    "Em `reply`, UM resumo curto e humano do que você resolveu (cite os assuntos, não as keys), "
    "e NO MÁXIMO uma pergunta, só se ela destravar uma tarefa que ficou. Se não mexeu em nada, reply vazio."
)


def _split(ref: str) -> tuple[str, str]:
    ref = (ref or "").strip()
    if ":" in ref:
        node_type, key = ref.split(":", 1)
        return node_type.strip(), key.strip()
    return "task", ref


def reconcile_stale_tasks(
    atlas, conversation=None, brain: NexusBrain | None = None, now: datetime | None = None,
    *, days: int = 14, limit: int = 8,
) -> dict:
    """Reconcilia tarefas paradas com a conversa. Retorna contadores + `message` (ou None).

    Mutações passam pelo choke point (`apply_mutations`, soft) — tudo logado e reversível.
    Tarefas mantidas ganham `touch` (não voltam à mira por mais um ciclo).
    """
    tasks = atlas.stale_open_tasks(days=days, limit=limit)
    if not tasks:
        return {"completed": 0, "archived": 0, "kept": 0, "message": None}

    evidence = ""
    if conversation is not None:
        try:
            turns = conversation.recent_all(limit=60)
            evidence = "\n".join(f"[{t.created_at[:10]}] {t.role}: {t.text[:160]}" for t in turns)
        except Exception:
            evidence = ""

    task_lines = "\n".join(f"- {t['ref']}  ({t['label'][:80]}) parada desde {t['since']}" for t in tasks)
    brain = brain or NexusBrain()
    context = BrainContext(
        message_text=(
            f"{DIRECTIVE}\n\nTAREFAS PARADAS:\n{task_lines}\n\n"
            f"CONVERSA RECENTE (evidência):\n{evidence or '(sem histórico)'}"
        ),
        now=now or datetime(2026, 1, 1),
        graph_nodes=[t["ref"] for t in tasks],
    )
    decision = brain.think(context)

    valid = {t["ref"] for t in tasks}
    completed = [_split(key) for key in decision.complete if (key or "").strip() in valid]
    archived = [_split(key) for key in decision.delete if (key or "").strip() in valid]
    diff = atlas.apply_mutations(completed=completed, deleted=archived, soft_delete=True, source="cron")
    done_refs = set(diff["applied"]["completed"]) | set(diff["applied"]["archived"])

    kept = [t for t in tasks if t["ref"] not in done_refs]
    for task in kept:
        try:
            atlas.touch_node(task["ref"])
        except Exception:
            pass

    # Mensagem: só quando algo foi RESOLVIDO (silêncio > relatório vazio). Prefere o texto
    # do cérebro (humano); se vier vazio, monta um resumo determinístico com os rótulos.
    message = None
    if done_refs:
        reply = (decision.reply or "").strip()
        if len(reply) >= 8:
            message = reply
        else:
            labels = {t["ref"]: t["label"] for t in tasks}
            parts = []
            if diff["applied"]["completed"]:
                parts.append("concluí: " + "; ".join(labels.get(r, r) for r in diff["applied"]["completed"]))
            if diff["applied"]["archived"]:
                parts.append("arquivei (reversível): " + "; ".join(labels.get(r, r) for r in diff["applied"]["archived"]))
            message = "🧹 Faxina de tarefas — " + " · ".join(parts) + ". Errei algo? Me fala que eu ajusto."

    return {
        "completed": len(diff["applied"]["completed"]),
        "archived": len(diff["applied"]["archived"]),
        "kept": len(kept),
        "message": message,
    }
