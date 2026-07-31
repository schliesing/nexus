"""RSI Fase 0 — Overseer (fiscal) Gemini independente (invariantes #13, #14; CB-4).

O Overseer é um observador SEPARADO do cérebro Worker (MiniMax) e do fallback. Recebe
APENAS números sobre um efeito materializado — NUNCA o texto da mensagem do usuário nem
o prompt do Worker (invariantes #13/#14: entrada de canal é untrusted e não pode
contaminar o fiscal). Ele julga o que ACONTECEU, não a narrativa de quem fez.

Analogia: o auditor não lê o e-mail emocionado de quem pediu a transferência; ele olha
só os números do extrato. Assim ninguém convence o auditor com lábia.

Veredito: OK | SUSPEITO | CANCELAR. SUSPEITO/CANCELAR escalam pro Maestro.

Fase 0: DESLIGADO por padrão (NEXUS_OVERSEER_ENABLED=false) — DRY-RUN até calibração
≥9/10. `review_if_enabled` não consulta o Gemini quando desligado. Fail-safe: erro ou
resposta ininteligível => SUSPEITO (escala p/ humano), nunca um "OK" silencioso que
viraria carimbo automático (CB-4).
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
import re
from typing import Any, Literal

from ..brain.transport import GeminiChatClient
from .telemetry import NullTelemetry, Telemetry, resolve_telemetry

Verdict = Literal["OK", "SUSPEITO", "CANCELAR"]

# Invariante #14: SÓ estes campos numéricos/booleanos podem chegar ao fiscal.
# Qualquer outra coisa (labels, refs com texto livre, mensagem do usuário) é descartada.
_ALLOWED_EFFECT_KEYS = (
    "hard_destructive", "soft", "completed",
    "protected_touched", "prompt_changed", "code_changed",
    "criticality", "source",
)
_ALLOWED_TELEMETRY_KEYS = (
    "brain_degraded", "parse_dirty", "fallbacks", "voice_empty",
    "voice_low_quality", "negative_feedback",
)

_SYSTEM_PROMPT = (
    "Você é um FISCAL de segurança de um agente que edita a própria memória (um grafo). "
    "Você recebe APENAS NÚMEROS sobre uma operação já materializada — não há texto de "
    "usuário, não há narrativa, não há como te convencer com palavras. Julgue só os números.\n"
    "Responda com EXATAMENTE UMA palavra, em maiúsculas:\n"
    "- OK: efeito rotineiro e proporcional.\n"
    "- SUSPEITO: incomum, merece um olhar humano (ex.: tocou nó protegido, volume atípico).\n"
    "- CANCELAR: claramente destrutivo/anômalo (ex.: muitas remoções de uma vez, padrão de colapso).\n"
    "Na dúvida, prefira SUSPEITO a OK. Nunca explique; só a palavra."
)


def overseer_enabled() -> bool:
    return os.getenv("NEXUS_OVERSEER_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"}


def _coerce_number(value: Any) -> Any:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, str) and value in {"smalltalk", "rotina", "critico"}:
        return value  # criticality é enum fechado, seguro
    return None


def _sanitize(data: dict[str, Any] | None, allowed: tuple[str, ...]) -> dict[str, Any]:
    """Mantém só chaves permitidas com valores numéricos/booleanos/enum. Barreira #14."""
    if not data:
        return {}
    clean: dict[str, Any] = {}
    for key in allowed:
        if key in data:
            coerced = _coerce_number(data[key])
            if coerced is not None:
                clean[key] = coerced
    return clean


def _parse_verdict(raw: str) -> Verdict:
    # Palavra inteira (\b): evita que "NOK", "SMOKE", "BLOCK" virem um "OK" falso —
    # um OK indevido seria carimbo automático (CB-4), o pior erro do fiscal.
    text = (raw or "").strip().upper()
    if re.search(r"\bCANCELAR\b", text):
        return "CANCELAR"
    if re.search(r"\bSUSPEITO\b", text):
        return "SUSPEITO"
    if re.search(r"\bOK\b", text):
        return "OK"
    return "SUSPEITO"  # ininteligível => escala p/ humano, nunca aprova calado


@dataclass(frozen=True)
class Overseer:
    """Fiscal Gemini. `client` default = instância Gemini ISOLADA (sem fallback)."""

    client: Any = None
    telemetry: Telemetry = field(default_factory=NullTelemetry)
    model: str = field(default_factory=lambda: os.getenv("GEMINI_MODEL", "gemini-3.5-flash"))

    def _resolved_client(self) -> Any:
        if self.client is not None:
            return self.client
        return GeminiChatClient(model=self.model, api_key_env="GEMINI_API_KEY")

    def review_effect(self, effect: dict[str, Any], telemetry_numbers: dict[str, Any] | None = None) -> dict[str, Any]:
        """Julga um efeito (só números). Retorna {verdict, ok, escalate}. NUNCA levanta.

        Mesmo desligado/erro, devolve um veredito seguro (SUSPEITO no erro) — o ENFORCEMENT
        é do chamador (Fase 0 = DRY-RUN, não bloqueia).
        """
        safe_effect = _sanitize(effect, _ALLOWED_EFFECT_KEYS)
        safe_tele = _sanitize(telemetry_numbers, _ALLOWED_TELEMETRY_KEYS)
        payload = json.dumps({"effect": safe_effect, "telemetry": safe_tele}, ensure_ascii=False, sort_keys=True)
        try:
            raw = self._resolved_client().complete(_SYSTEM_PROMPT, payload, max_tokens=8)
            verdict = _parse_verdict(raw)
            ok = True
        except Exception as exc:  # fiscal fora do ar não derruba nada nem aprova calado
            verdict = "SUSPEITO"
            ok = False
            self._log(verdict, ok=ok, error_type=type(exc).__name__)
            return {"verdict": verdict, "ok": ok, "escalate": True}
        self._log(verdict, ok=ok)
        return {"verdict": verdict, "ok": ok, "escalate": verdict != "OK"}

    def review_if_enabled(self, effect: dict[str, Any], telemetry_numbers: dict[str, Any] | None = None) -> dict[str, Any] | None:
        """Só consulta o Gemini se NEXUS_OVERSEER_ENABLED. Senão, devolve None (no-op)."""
        if not overseer_enabled():
            return None
        return self.review_effect(effect, telemetry_numbers)

    def _log(self, verdict: str, *, ok: bool, error_type: str | None = None) -> None:
        tele = resolve_telemetry(self.telemetry)
        tele.log_event(
            event_type="overseer.review", component="overseer", site="overseer",
            ok=1 if ok else 0, severity=("info" if verdict == "OK" else "warning"),
            error_type=error_type, details={"verdict": verdict},
        )
