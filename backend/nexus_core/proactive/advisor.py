"""Conselheiro de rotina — o plano ORIGINAL do Rafa: o Nexus concatena tudo que observou (rotina,
tarefas, anotações/ideias/decisões) e, periodicamente, devolve FEEDBACK + SUGESTÕES + OPÇÕES pra
ele melhorar a própria rotina. É a reflexão de fundo (semanal), acima do coach diário. Reusa o
anti-repetição e o aprendizado por feedback (não repete, e aprende o que o Rafa acha útil)."""

from __future__ import annotations

import json
from datetime import datetime

from ..brain import BrainContext, NexusBrain
from .insights import filter_fresh_insights, learning_prompt_block, record_proactive

ADVISOR_DIRECTIVE = (
    "CONSELHO DE ROTINA (reflexão periódica do Nexus — NÃO é o Rafa falando agora). Abaixo está o "
    "PANORAMA do que você vem observando: atividades recorrentes, tarefas/promessas em aberto e as "
    "anotações/ideias/decisões recentes do Rafa. Sua tarefa é CONECTAR OS PONTOS e trazer, de forma "
    "parceira e ESPECÍFICA (nada de conselho genérico de coach de internet):\n"
    "1) 1 a 2 PADRÕES reais que você notou na rotina/trabalho dele — baseados NOS DADOS, não em achismo.\n"
    "2) SUGESTÕES concretas e pequenas de melhoria (aplicáveis já).\n"
    "3) OPÇÕES pra ele escolher quando fizer sentido (ex.: 'quer que eu foque em A, B ou C?').\n"
    "Escreva no `reply` um texto humano e direto (algumas linhas tudo bem). Traga só o que for ÚTIL DE "
    "VERDADE — se não houver base pra nada de valor, reply vazio. Ponha cada ponto forte também em `insights`."
)


def build_routine_advice(
    atlas, brain: NexusBrain | None = None, now: datetime | None = None
) -> tuple[str, str | None] | None:
    """Reflexão de rotina => `(texto, batch)` pro 👍/👎, ou None quando não há base útil.

    Só olha; não muta nada no grafo. Reusa o mesmo `proactive_sent` (anti-repetição + feedback)."""
    activities = atlas.activity_counts(days=30) if hasattr(atlas, "activity_counts") else []
    try:
        digest = atlas.behavioral_digest()
    except Exception:
        digest = {"open_tasks": [], "activity": []}
    knowledge = atlas.recent_knowledge(days=30, now=now) if hasattr(atlas, "recent_knowledge") else []

    # Sem matéria-prima suficiente pra um conselho honesto => silêncio.
    if not activities and not knowledge and not digest.get("open_tasks"):
        return None

    aprendizado = learning_prompt_block(atlas, now)  # não repetir + aprender com feedback
    panorama = {
        "atividades_recorrentes_30d": activities,
        "tarefas_e_promessas_abertas": [t.get("label") for t in digest.get("open_tasks", [])][:20],
        "anotacoes_recentes": knowledge,
    }
    brain = brain or NexusBrain()
    context = BrainContext(
        message_text=(
            f"{ADVISOR_DIRECTIVE}{aprendizado}\n\n"
            f"PANORAMA DO RAFA:\n{json.dumps(panorama, ensure_ascii=False, indent=2)}"
        ),
        now=now or datetime(2026, 1, 1),
    )
    decision = brain.think(context)
    fresh = filter_fresh_insights(atlas, decision.insights, now)

    text = (decision.reply or "").strip()
    if not text or len(text) < 8:
        if not fresh:
            return None
        batch = record_proactive(atlas, fresh[:4])
        return "🧭 Um panorama da sua rotina:\n" + "\n".join(f"• {i}" for i in fresh[:4]), batch

    batch = record_proactive(atlas, fresh[:4]) if fresh else None
    body = "🧭 " + text
    if fresh:
        body += "\n" + "\n".join(f"• {i}" for i in fresh[:4])
    return body, batch
