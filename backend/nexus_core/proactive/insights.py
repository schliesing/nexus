from __future__ import annotations

import json
import uuid
from datetime import datetime

from ..brain import BrainContext, NexusBrain

COACH_DIRECTIVE = (
    "Você é o coach do Rafa. Detecte PADRÕES e CORRELAÇÕES: frequência "
    "(ex.: 'treinou só 3x essa semana, bora pra 5'), tendências de inatividade "
    "(ex.: 'depois do treino você costuma ficar em casa — aproveita a tarde hoje?') e "
    "PROMESSAS não cumpridas nas memórias (ex.: 'você disse que ia mandar mensagem pro Fulano'). "
    "Cobre de forma parceira, nunca chata."
)
SUPPORTIVE_DIRECTIVE = (
    "Seja acolhedor e empático: valide o esforço do Rafa, reconheça o que ele já fez, "
    "passe leveza ('tá tudo certo', 'você merece esse descanso'). Sem cobrança pesada."
)


def learning_prompt_block(atlas, now: datetime | None = None) -> str:
    """Bloco de prompt COMPARTILHADO por todo proativo (coach, conselheiro de rotina): o que o
    Nexus JÁ falou (não repetir) + o que o Rafa curtiu 👍/marcou como ruído 👎 (aprender O QUE
    dizer). Assim qualquer mensagem proativa nasce sem repetir e alinhada ao gosto do Rafa."""
    block = ""
    if hasattr(atlas, "recent_proactive"):
        try:
            recentes = [r.get("text", "") for r in atlas.recent_proactive(days=14, now=now) if r.get("text")]
        except Exception:
            recentes = []
        if recentes:
            bullets = "\n".join(f"- {t}" for t in recentes[:12])
            block += ("\n\nVOCÊ JÁ DISSE isto ao Rafa nos últimos dias — NÃO repita, traga algo NOVO "
                      f"(ou fique em silêncio se não houver novidade útil):\n{bullets}")
    if hasattr(atlas, "recent_proactive_feedback"):
        try:
            fb = atlas.recent_proactive_feedback(days=30, now=now)
        except Exception:
            fb = {"up": [], "down": []}
        partes = []
        if fb.get("up"):
            partes.append("O Rafa marcou como ÚTEIS (traga MAIS desse tipo):\n"
                          + "\n".join(f"- {t}" for t in fb["up"][:6]))
        if fb.get("down"):
            partes.append("O Rafa marcou como RUÍDO (EVITE esse tipo de aviso):\n"
                          + "\n".join(f"- {t}" for t in fb["down"][:6]))
        if partes:
            block += "\n\n" + "\n\n".join(partes)
        if len(fb.get("down", [])) >= 3 and not fb.get("up"):
            block += ("\n\nO Rafa tem achado esses avisos mais ruído que ajuda — seja MUITO seletivo: "
                      "só fale se for claramente útil, senão reply vazio.")
    return block


def filter_fresh_insights(atlas, insights: list[str] | None, now: datetime | None = None) -> list[str]:
    """Backstop determinístico: tira os insights que já foram ditos recentemente (~duplicata)."""
    fresh: list[str] = []
    for ins in (insights or []):
        ins = (ins or "").strip()
        if not ins:
            continue
        try:
            if atlas.is_proactive_repeat(ins, days=14, now=now):
                continue
        except Exception:
            pass
        fresh.append(ins)
    return fresh


def record_proactive(atlas, texts: list[str]) -> str | None:
    """Marca insights realmente enviados p/ não repetir depois (só os insights, não a saudação).
    Agrupa-os num `batch` p/ o 👍/👎 do Rafa valer pra mensagem inteira. Retorna o batch (ou None
    se nada gravou). NUNCA levanta."""
    if not hasattr(atlas, "record_proactive_sent"):
        return None
    batch = f"pb-{uuid.uuid4().hex[:12]}"
    gravou = False
    for t in texts:
        t = (t or "").strip()
        if not t:
            continue
        try:
            atlas.record_proactive_sent(kind="insight", text=t, batch=batch)
            gravou = True
        except Exception:
            pass
    return batch if gravou else None


def build_coach_message(
    atlas,
    brain: NexusBrain | None = None,
    now: datetime | None = None,
    coach_mode: bool = True,
    supportive_mode: bool = False,
) -> tuple[str, str | None] | None:
    """Mensagem proativa diária. Coach e Compreensivo são combináveis; se ambos estiverem
    desligados, retorna None (silêncio). Retorna `(texto, batch)` — `batch` identifica os
    insights desta mensagem pro 👍/👎 do Rafa (None quando a msg não tem insight avaliável)."""
    if not coach_mode and not supportive_mode:
        return None
    digest = atlas.behavioral_digest()
    if not digest["activity"] and not digest["open_tasks"]:
        return None

    if coach_mode and supportive_mode:
        tone = f"{COACH_DIRECTIVE}\n{SUPPORTIVE_DIRECTIVE}\nEquilibre cobrança e acolhimento."
    elif coach_mode:
        tone = COACH_DIRECTIVE
    else:
        tone = SUPPORTIVE_DIRECTIVE

    aprendizado = learning_prompt_block(atlas, now)  # anti-repetição + feedback (compartilhado)
    brain = brain or NexusBrain()
    payload = json.dumps(digest, ensure_ascii=False, indent=2)
    context = BrainContext(
        message_text=(
            "MENSAGEM PROATIVA (rotina interna — o Rafa NÃO falou agora). Você está se antecipando.\n"
            f"{tone}\nMáximo 3 itens, curtos. Se não houver nada útil, reply vazio.{aprendizado}\n\n"
            f"DADOS DO RAFA:\n{payload}"
        ),
        now=now or datetime(2026, 1, 1),
    )
    decision = brain.think(context)
    fresh = filter_fresh_insights(atlas, decision.insights, now)

    text = (decision.reply or "").strip()
    if not text or len(text) < 8:
        # Resposta é insight puro: só os FRESCOS valem; tudo repetido => silêncio (melhor que repetir).
        if not fresh:
            return None
        batch = record_proactive(atlas, fresh[:3])
        return "\n".join(f"• {i}" for i in fresh[:3]), batch

    # Reply + insights frescos (os repetidos foram cortados).
    if fresh:
        batch = record_proactive(atlas, fresh[:3])
        return text + "\n" + "\n".join(f"• {i}" for i in fresh[:3]), batch
    # Só saudação, sem insight avaliável: manda, mas sem botão de feedback.
    return text, None
