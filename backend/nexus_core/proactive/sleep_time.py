"""RSI Fase A — Sleep-time consolidation (Letta+Berkeley, arXiv:2504.13171).

O "sonho" do Nexus: uma vez por dia, de madrugada, ele revê o próprio dia e consolida
aprendizados (auto-observações) — fora do hot-path, sem atrapalhar conversa. Reusa a
cadência durável (settings + lock) pra rodar 1x/dia mesmo com restart.

Desligado por padrão (NEXUS_SLEEPTIME_ENABLED=false). As auto-observações geradas nascem
low-confidence e NÃO realimentam evolução até serem corroboradas por telemetria real.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from ..rsi import config


def _utc(now: datetime) -> datetime:
    return now if now.tzinfo else now.replace(tzinfo=timezone.utc)


def maybe_sleep_time(store: Any, now: datetime, *, client: Any = None) -> dict | None:
    """Roda o sleep-time se: ligado, já passou da hora local configurada, e ainda não
    rodou hoje (cadência durável). Retorna o resumo, ou None se não rodou.

    `now` é hora LOCAL (para o gate de hora); a cadência usa UTC absoluto por dentro.
    """
    if not config.sleeptime_enabled():
        return None
    if now.hour < config.sleeptime_hour():
        return None  # ainda não deu a hora (ex.: roda só depois das 3h)

    # Guarda por DATA-CALENDÁRIO local (mesmo padrão do pulso): 1x/dia, ancorado logo após a
    # hora configurada. A cadência antiga por intervalo (20h) DESLIZAVA o "sonho" — chegou a
    # rodar ao meio-dia — porque cada rodada empurrava a próxima janela pra frente.
    today = now.date().isoformat()
    if store.get_setting("cadence.sleeptime.last_date", "") == today:
        return None

    utc_now = _utc(now)
    if not store.cadence_try_lock("sleeptime", utc_now, ttl_seconds=3600):
        return None
    # Marca ANTES do trabalho (mesma escolha do _maybe_consolidate): com tick de 30s,
    # marcar-depois viraria retry-storm de LLM se o provider cair à noite.
    # Seguro porque reflect_on_recent é totalmente defensivo (captura tudo, nunca levanta).
    store.set_setting("cadence.sleeptime.last_date", today)
    store.cadence_mark_ran("sleeptime", utc_now)  # trilha de auditoria (timestamp exato)
    try:
        from ..rsi.reflexion import reflect_on_recent
        result = reflect_on_recent(store, client=client, now=utc_now)
        if hasattr(store, "log_event"):
            store.log_event(
                event_type="sleeptime.ran", component="sleeptime", site="cron", ok=1,
                details={"observations": result.get("observations", 0)},
            )
        return result
    finally:
        store.cadence_release_lock("sleeptime")
