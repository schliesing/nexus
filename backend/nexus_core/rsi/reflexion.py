"""RSI Fase A — Reflexion: aprender com a própria falha (arXiv:2303.11366).

Duas frentes, ambas seguras e desligadas por padrão:
- REATIVA: quando o cérebro produz um JSON quebrado, em vez de já degradar, tenta UMA
  vez de novo com uma dica corretiva (hard-cap 1 retry). É o "respira e tenta de novo".
- PROATIVA: no sleep-time, varre as FALHAS do dia (só números/tipos — nunca texto do
  usuário) e deixa o LLM resumir padrões em `self_observations` low-confidence.

CB-2 (circuit-breaker): se o cérebro está degradando demais (muitos `brain.degraded`
numa janela curta), o proativo se pausa — não adianta "sonhar" com o motor falhando.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from . import config

# Falhas que valem reflexão (todas estruturais — nunca conteúdo do usuário).
FAILURE_EVENTS = (
    "brain.degraded", "brain.parse_dirty", "llm.fallback_triggered",
    "voice.low_quality", "voice.empty", "user.negative_feedback",
    "memory.mutation_failed", "memory.critical_mutation",
)

_RETRY_HINT = (
    "ATENÇÃO: sua resposta anterior NÃO era um JSON válido. Responda agora APENAS com o "
    "objeto JSON pedido — sem texto antes ou depois, sem cercas de código, sem comentários."
)

_REFLECT_SYSTEM = (
    "Você é a parte reflexiva de um assistente, revendo as PRÓPRIAS falhas do dia. "
    "Você recebe só CONTAGENS de tipos de falha (sem texto de usuário). Escreva no MÁXIMO "
    "3 observações curtas e acionáveis sobre o que pode estar errado e o que tentar — uma por "
    "linha, em português, sem numeração. Se os números forem baixos/irrelevantes, responda 'NADA'."
)


def reactive_retry_hint() -> str:
    """Dica corretiva para o retry reativo após um JSON quebrado."""
    return _RETRY_HINT


def _utc(now: datetime | None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    return now if now.tzinfo else now.replace(tzinfo=timezone.utc)


def should_pause_proactive(store: Any, now: datetime | None = None) -> bool:
    """CB-2: True se houver mais que o limiar de `brain.degraded` na janela recente."""
    now = _utc(now)
    since = (now - timedelta(minutes=config.degraded_pause_window_min())).isoformat()
    try:
        count = store.count_events_since("brain.degraded", since)
    except Exception:
        return False  # se nem dá pra medir, não trava o proativo
    return count > config.degraded_pause_threshold()


def reflect_on_recent(
    store: Any, client: Any = None, *, now: datetime | None = None,
    max_events: int = 20, max_observations: int = 3,
) -> dict:
    """Varre as falhas recentes e grava até `max_observations` auto-observações.

    Alimenta o LLM SÓ com contagens por tipo (invariantes #13/#14: nada de texto do
    usuário). As observações nascem low-confidence e não-corroboradas.
    """
    now = _utc(now)
    since = (now - timedelta(hours=24)).isoformat()
    try:
        events = store.recent_events(since_iso=since, event_types=list(FAILURE_EVENTS), limit=max_events)
    except Exception as exc:
        return {"observations": 0, "error": type(exc).__name__}
    if not events:
        return {"observations": 0, "skipped": "sem falhas no período"}

    counts: dict[str, int] = {}
    for ev in events:
        counts[ev["event_type"]] = counts.get(ev["event_type"], 0) + 1

    if client is None:
        from ..brain.transport import build_chat_client_from_env
        client = build_chat_client_from_env()

    import json
    try:
        raw = client.complete(_REFLECT_SYSTEM, json.dumps({"falhas_por_tipo": counts}, ensure_ascii=False), max_tokens=300)
    except Exception as exc:
        return {"observations": 0, "error": type(exc).__name__, "events_seen": len(events)}

    observations = _parse_observations(raw, max_observations)
    for obs in observations:
        store.add_self_observation(kind="reflexion", observation=obs, confidence=0.3, source_count=len(events))
    return {"observations": len(observations), "events_seen": len(events), "counts": counts}


def _parse_observations(raw: str, cap: int) -> list[str]:
    text = (raw or "").strip()
    if not text or text.upper().startswith("NADA"):
        return []
    lines = []
    for line in text.splitlines():
        line = line.strip().lstrip("-•*0123456789. ").strip()
        # Exige conteúdo real: descarta linhas que sobraram só com pontuação/emoji.
        if line and line.upper() != "NADA" and any(ch.isalnum() for ch in line):
            lines.append(line[:300])
        if len(lines) >= cap:
            break
    return lines
