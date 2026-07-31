"""RSI Fase B — Promptbreeder: evoluir prompts com fitness ancorado FORA do Worker.

A ideia: gerar variações de um prompt e ficar com a melhor. O PERIGO é deixar o
próprio Worker dizer "minha resposta ficou ótima" e isso virar fitness (invariante #1).
Por isso aqui:
- PROPOR variante é seguro (só texto; não muda comportamento).
- FITNESS é medido por SINAIS EXTERNOS: feedback negativo, degradação do cérebro,
  parse sujo — tudo da telemetria, nunca auto-reportado pelo Worker.
- APLICAR uma variante é CRÍTICO → exige token de aprovação do Maestro. Sem token,
  só fica STAGED (proposta registrada), nunca ativa sozinha.
- Toda troca de prompt guarda o anterior (rollback/CB-5).

Prompts ficam externalizados em settings `prompt.<key>` (com default embutido no código).
Gated por NEXUS_PROMPTBREEDER_ENABLED no chamador.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Any

from ..security import validate_webhook_secret

# Variante de prompt só ativa com tamanho de entrada limitado (evita estourar contexto).
_MAX_PROMPT_CHARS = 6000

# Penalidades por tipo de sinal externo (quanto MAIOR o sinal, PIOR o fitness).
_PENALTY = {
    "user.negative_feedback": 3.0,
    "brain.degraded": 2.0,
    "brain.parse_dirty": 1.0,
    "llm.fallback_triggered": 0.5,
}

_VARIANT_SYSTEM = (
    "Você reescreve o prompt-base de um assistente para deixá-lo MAIS claro e robusto, "
    "SEM mudar o propósito nem inventar capacidades. Devolva APENAS o novo prompt, sem "
    "comentários, sem cercas de código. Mantenha o mesmo idioma e tom do original."
)


def _key(name: str) -> str:
    return f"prompt.{name}"


def get_prompt(store: Any, name: str, default: str) -> str:
    """Prompt ativo: settings `prompt.<name>` se existir, senão o default do código.

    ⚠️ WIRING PENDENTE: `brain/prompt.build_system_prompt()` ainda NÃO consulta esta função — o
    system prompt do cérebro vem 100% do PERSONA hardcoded. Logo, aplicar uma variante hoje é um
    NO-OP funcional (o comportamento do Nexus não muda). Antes de ligar NEXUS_PROMPTBREEDER_ENABLED
    em produção, `build_system_prompt` precisa passar a chamar `get_prompt(store, "system", PERSONA)`.
    O boot (`_check_rsi_readiness`) alerta se a flag for ligada sem essa ligação existir."""
    return store.get_setting(_key(name), default)


def fitness(store: Any, *, window_hours: int = 24, now: datetime | None = None) -> float:
    """Fitness ancorado FORA do Worker: 1.0 ótimo, cai com sinais externos ruins.

    NUNCA usa confidence/parse_clean auto-reportados como mérito (invariante #1).
    Quanto mais feedback negativo/degradação na janela, menor o fitness.
    """
    now = now or datetime.now(timezone.utc)
    since = (now - timedelta(hours=window_hours)).isoformat()
    penalty = 0.0
    for event_type, weight in _PENALTY.items():
        try:
            penalty += weight * store.count_events_since(event_type, since)
        except Exception:
            continue
    # Mapeia penalidade acumulada para (0, 1]: 0 penalidade => 1.0; cresce => tende a 0.
    return 1.0 / (1.0 + penalty)


def _approved(approval_tok: str | None) -> bool:
    """Token do Maestro válido = HMAC contra NEXUS_MAESTRO_APPROVAL_SECRET.

    Fail-closed: sem o segredo configurado, NENHUM token é válido (só staging).
    Truthiness sozinha NUNCA autoriza (qualquer string passaria — invariante crítico).
    """
    return validate_webhook_secret(approval_tok, os.getenv("NEXUS_MAESTRO_APPROVAL_SECRET", ""))


def propose_variant(store: Any, name: str, default: str, client: Any) -> str | None:
    """Gera uma variante do prompt atual. NÃO aplica. None se o LLM falhar."""
    current = get_prompt(store, name, default)[:_MAX_PROMPT_CHARS]
    try:
        raw = client.complete(_VARIANT_SYSTEM, current, max_tokens=1200)
    except Exception:
        return None
    variant = (raw or "").strip()
    if not variant or variant == current:
        return None
    return variant


def _too_long(variant: str) -> bool:
    """Variante acima do teto NÃO pode ser staged/aplicada (evita estourar contexto — o
    limite prometido pelo módulo agora vale pra SAÍDA, não só pra entrada)."""
    return len(variant or "") > _MAX_PROMPT_CHARS


def stage_variant(store: Any, name: str, variant: str) -> bool:
    """Registra a proposta (NÃO ativa) e sinaliza que precisa do Maestro. Idempotente.
    Recusa (False) se a variante passa do teto de tamanho."""
    if _too_long(variant):
        if hasattr(store, "log_event"):
            store.log_event(
                event_type="prompt.variant_rejected", component="promptbreeder", site="cron",
                ok=0, severity="warning", details={"prompt": name, "reason": "too_long"},
            )
        return False
    store.set_setting(f"{_key(name)}.proposed", variant)
    if hasattr(store, "log_event"):
        store.log_event(
            event_type="maestro.approval_needed", component="promptbreeder", site="cron",
            ok=1, severity="warning", details={"what": "prompt_variant", "prompt": name},
        )
    return True


def apply_variant(store: Any, name: str, variant: str, *, approval_tok: str | None) -> bool:
    """Ativa a variante SÓ com token do Maestro (troca de prompt = CRÍTICA).

    Guarda o prompt anterior + marca `has_previous` para rollback (CB-5) mesmo na PRIMEIRA
    aplicação (quando o anterior era vazio = usava o default de fábrica).
    Token inválido/ausente: NÃO aplica, deixa staged. Variante longa demais: recusa.
    """
    if _too_long(variant):
        if hasattr(store, "log_event"):
            store.log_event(
                event_type="prompt.variant_rejected", component="promptbreeder", site="cron",
                ok=0, severity="warning", details={"prompt": name, "reason": "too_long"},
            )
        return False
    if not _approved(approval_tok):
        stage_variant(store, name, variant)
        return False
    previous = store.get_setting(_key(name), "")
    store.set_setting(f"{_key(name)}.previous", previous)
    store.set_setting(f"{_key(name)}.has_previous", "1")  # sentinel: houve aplicação (mesmo se previous="")
    store.set_setting(_key(name), variant)
    store.set_setting(f"{_key(name)}.proposed", "")  # aplicada => staged não é mais fonte-da-verdade
    if hasattr(store, "log_event"):
        store.log_event(
            event_type="prompt.changed", component="promptbreeder", site="cron",
            ok=1, severity="warning", details={"prompt": name, "approved": True},
        )
    return True


def rollback_variant(store: Any, name: str, default: str = "") -> bool:
    """Restaura o prompt anterior (CB-5: drift abaixo do baseline). True se reverteu.

    Usa o sentinel `has_previous` (não string vazia) pra distinguir 'nunca aplicado' de
    'anterior era o default'. Se o anterior era vazio (primeira aplicação sobre o default de
    fábrica), volta pro `default` recebido — sempre há um destino de rollback VÁLIDO.
    """
    if store.get_setting(f"{_key(name)}.has_previous", "") != "1":
        return False  # nunca foi aplicada variante nenhuma => nada a reverter
    previous = store.get_setting(f"{_key(name)}.previous", "")
    target = previous if previous else default  # previous vazio = voltar ao default de fábrica
    store.set_setting(_key(name), target)
    store.set_setting(f"{_key(name)}.has_previous", "")  # consumido: evita double-rollback
    store.set_setting(f"{_key(name)}.previous", "")
    if hasattr(store, "log_event"):
        store.log_event(
            event_type="prompt.rolled_back", component="promptbreeder", site="cron",
            ok=1, severity="warning", details={"prompt": name},
        )
    return True
