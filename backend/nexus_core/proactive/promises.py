"""Follow-through de promessas — o Nexus cobra o que o Rafa disse que ia fazer, gentilmente,
até resolver. Diferente da faxina de tarefas (que resolve tarefa parada em SILÊNCIO), aqui ele
PERGUNTA "rolou aquilo?" de forma parceira — com cooldown e TETO de cobranças pra nunca virar
chato (regra "cobra parceiro, nunca chata"). Resolve sozinho quando a conversa já mostra que foi
feito. Uma promessa = task com props.promise=true (o cérebro marca na captura).
"""

from __future__ import annotations

from datetime import datetime

from ..brain import BrainContext, NexusBrain

DIRECTIVE = (
    "FOLLOW-UP DE PROMESSAS (rotina interna do Nexus — NÃO é o Rafa falando agora). Abaixo: coisas "
    "que o Rafa disse que IA FAZER (compromissos que dependem só dele) + trechos recentes da conversa. "
    "Faça DUAS coisas:\n"
    "1) Se a conversa mostra que ele JÁ FEZ (mesmo com outras palavras) => a key vai em `complete`.\n"
    "2) Pras que seguem em ABERTO, escreva em `reply` UMA cutucada curta, parceira e ESPECÍFICA "
    "perguntando se rolou (ex.: 'e aquela mensagem pro Fulano, conseguiu mandar?'). No MÁXIMO DUAS "
    "por vez, natural, leve, sem cobrança pesada — você é parceiro, não chefe. Se todas já foram "
    "feitas, reply vazio.\n"
    "Use SOMENTE as keys EXATAS listadas. NUNCA invente conclusão — na dúvida, deixa aberta."
)


def _split(ref: str) -> tuple[str, str]:
    ref = (ref or "").strip()
    if ":" in ref:
        node_type, key = ref.split(":", 1)
        return node_type.strip(), key.strip()
    return "task", ref


def reconcile_promises(
    atlas, conversation=None, brain: NexusBrain | None = None, now: datetime | None = None,
    *, limit: int = 2,
) -> dict:
    """Cobra as promessas em aberto (gentil) e resolve as que a conversa mostra já feitas.

    Retorna {resolved, nudged, message}. `message` é a cutucada (ou None se nada a cobrar).
    Conclusões passam pelo choke point (`apply_mutations`) — logadas e não-destrutivas.
    """
    promises = atlas.open_promises(limit=limit, now=now)
    if not promises:
        return {"resolved": 0, "nudged": 0, "message": None}

    evidence = ""
    if conversation is not None:
        try:
            turns = conversation.recent_all(limit=60)
            evidence = "\n".join(f"[{t.created_at[:10]}] {t.role}: {t.text[:160]}" for t in turns)
        except Exception:
            evidence = ""

    lines = "\n".join(f"- {p['ref']}  ({p['label'][:80]}) prometida em {p['since']}" for p in promises)
    brain = brain or NexusBrain()
    context = BrainContext(
        message_text=(
            f"{DIRECTIVE}\n\nPROMESSAS EM ABERTO:\n{lines}\n\n"
            f"CONVERSA RECENTE (evidência):\n{evidence or '(sem histórico)'}"
        ),
        now=now or datetime(2026, 1, 1),
        graph_nodes=[p["ref"] for p in promises],
    )
    decision = brain.think(context)

    valid = {p["ref"] for p in promises}
    completed = [_split(key) for key in decision.complete if (key or "").strip() in valid]
    diff = atlas.apply_mutations(completed=completed, source="cron")
    done = set(diff["applied"]["completed"])

    still_open = [p for p in promises if p["ref"] not in done]
    reply = (decision.reply or "").strip()
    message = None
    nudged = 0
    # Só cobra (e só marca cooldown) se REALMENTE sobrou promessa aberta e o cérebro escreveu algo.
    if still_open and len(reply) >= 8:
        message = reply
        for p in still_open:
            try:
                if atlas.mark_promise_nudged(p["ref"], now=now):
                    nudged += 1
            except Exception:
                pass

    return {"resolved": len(done), "nudged": nudged, "message": message}
