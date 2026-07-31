"""RSI — boletim diário de auto-avaliação (o Nexus se conta pro Rafa, no Telegram).

Tira a observação das mãos do Claude (que se perde entre sessões) e bota nas do Nexus
(que persiste em SQLite e roda cron sozinho). Uma vez por dia ele lê a própria caixa-preta
das últimas 24h e manda um resumo honesto: quantas vezes se recuperou de um erro sozinho,
quantas falhas teve, quantas auto-observações gerou. Só NÚMEROS da telemetria — nunca
texto de usuário (invariante #13).

Honesto por princípio: dia calmo é reportado como dia calmo, não inflado.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any


def build_daily_report(store: Any, now: datetime | None = None, *, window_hours: int = 24) -> str:
    """Monta o texto do boletim a partir da telemetria das últimas `window_hours`."""
    now = now or datetime.now(timezone.utc)
    since = (now - timedelta(hours=window_hours)).isoformat()

    def count(event_type: str) -> int:
        try:
            return store.count_events_since(event_type, since)
        except Exception:
            return 0

    llm_calls = count("llm.call")
    recovered = count("brain.reflexion_recovered")
    degraded = count("brain.degraded")
    parse_dirty = count("brain.parse_dirty")
    fallbacks = count("llm.fallback_triggered")
    audio_bad = count("voice.low_quality") + count("voice.empty")
    negative = count("user.negative_feedback")

    try:
        observations = [o for o in store.recent_self_observations(limit=50) if o.get("ts", "") >= since]
    except Exception:
        observations = []

    problems = degraded + parse_dirty + fallbacks + audio_bad + negative
    period = "últimas 24h" if window_hours <= 24 else f"últimos {window_hours // 24} dias"
    lines = [f"🧠 Boletim do Nexus — {period}"]

    if llm_calls == 0 and problems == 0:
        lines.append("\nDia calmo: quase não fui chamado e não tive percalços. Nada a relatar.")
        return "\n".join(lines)

    lines.append(f"\n• Conversas que processei: {llm_calls}")
    if recovered:
        lines.append(f"• Me recuperei sozinho de um erro: {recovered}x ✅")
    if problems == 0:
        lines.append("• Nenhuma falha registrada — rodei redondo. ✅")
    else:
        if degraded:
            lines.append(f"• Tropecei no raciocínio (cérebro degradado): {degraded}x")
        if parse_dirty:
            lines.append(f"• Saída malformada que tive que limpar: {parse_dirty}x")
        if fallbacks:
            lines.append(f"• Precisei do plano B (fallback de modelo): {fallbacks}x")
        if audio_bad:
            lines.append(f"• Áudio que não entendi direito: {audio_bad}x")
        if negative:
            lines.append(f"• Você sinalizou que não gostei da resposta: {negative}x")

    if observations:
        lines.append(f"\n💭 Aprendi {len(observations)} coisa(s) sobre mim hoje:")
        for obs in observations[:3]:
            text = (obs.get("observation") or "").strip()
            if text:
                lines.append(f"  — {text}")

    return "\n".join(lines)


def build_daily_report_if_notable(store: Any, now: datetime | None = None) -> str | None:
    """Boletim GATEADO: dia redondo = silêncio (proativo só quando agrega); fala quando
    houve percalço ou recuperação; e aos domingos manda o resumo da semana inteira.
    Mantém `build_daily_report` intacto pra quem quiser o texto incondicional."""
    now = now or datetime.now(timezone.utc)
    if now.weekday() == 6:  # domingo: resumão semanal, sempre
        return build_daily_report(store, now, window_hours=168)

    since = (now - timedelta(hours=24)).isoformat()

    def count(event_type: str) -> int:
        try:
            return store.count_events_since(event_type, since)
        except Exception:
            return 0

    problems = (
        count("brain.degraded") + count("brain.parse_dirty") + count("llm.fallback_triggered")
        + count("voice.low_quality") + count("voice.empty") + count("user.negative_feedback")
    )
    recovered = count("brain.reflexion_recovered")
    if problems == 0 and recovered == 0:
        return None
    return build_daily_report(store, now)
