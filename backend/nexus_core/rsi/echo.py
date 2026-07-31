"""RSI Fase C — ECHO: hindsight replay ("o que eu deveria ter feito").

Depois de uma falha, o Nexus imagina, em retrospecto, qual teria sido a resposta certa —
uma "lição sintética". O PERIGO é o sistema acreditar nas próprias lições inventadas e
evoluir em cima delas (alucinação que vira política). Por isso:

- A lição nasce como self_observation kind='echo', confidence baixa, corroborated=0.
- Ela NUNCA realimenta a evolução até o Rafa confirmar EXTERNAMENTE (corroborated=1).
- Segregada: ECHO nunca toca segurança nem propõe código (só texto de lição).

Alimentado SÓ por números/tipos da telemetria (invariante #13) — nada de texto do usuário.
Gated por NEXUS_ECHO_ENABLED no chamador. Default OFF.
"""

from __future__ import annotations

import json
from typing import Any

_HINDSIGHT_SYSTEM = (
    "Você revê, em retrospecto, um tipo de falha que aconteceu, recebendo APENAS a CONTAGEM "
    "por tipo de falha (sem texto de usuário). Escreva UMA lição curta e geral de como agir "
    "melhor da próxima vez — uma frase, em português. Se os números forem irrelevantes, 'NADA'."
)


def generate_hindsight(store: Any, failure_counts: dict[str, int], client: Any) -> str | None:
    """Gera UMA lição sintética (não-corroborada) a partir de contagens de falha.

    Recebe só {tipo: contagem} — nunca conteúdo do usuário. Guarda como self_observation
    kind='echo', corroborated=0. Retorna o id da observação, ou None se nada útil.
    """
    if not failure_counts or sum(failure_counts.values()) <= 0:
        return None  # dict vazio OU só zeros = nenhuma falha real; não gera lição de ruído
    try:
        raw = client.complete(_HINDSIGHT_SYSTEM, json.dumps({"falhas_por_tipo": failure_counts}, ensure_ascii=False), max_tokens=200)
    except Exception:
        return None
    lesson = (raw or "").strip()
    if not lesson or lesson.upper().startswith("NADA") or not any(c.isalnum() for c in lesson):
        return None
    return store.add_self_observation(
        kind="echo", observation=lesson[:300], confidence=0.2,
        source_count=sum(failure_counts.values()),
    )


def promote_hindsight(store: Any, obs_id: str, *, rafa_confirmed: bool) -> bool:
    """Promove uma lição a corroborada SÓ com confirmação EXTERNA do Rafa.

    Sem confirmação, não faz nada (a lição segue inerte, sem realimentar evolução).
    """
    if not rafa_confirmed:
        return False
    # Segregação estrutural (não só no docstring): promove SÓ observação kind='echo'. Se o id for
    # de outro tipo (ex.: 'reflexion'), recusa — ECHO nunca corrobora lição de outro subsistema.
    try:
        obs = {o["id"]: o for o in store.recent_self_observations(limit=200)}.get(obs_id)
    except Exception:
        obs = None
    if obs is not None and obs.get("kind") != "echo":
        return False
    return store.corroborate_self_observation(obs_id)
