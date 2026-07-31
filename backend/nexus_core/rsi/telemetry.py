"""Sink de telemetria estruturada do Nexus (RSI Fase 0).

Princípio: o Nexus precisa SABER quando falha. Hoje um "soluço" (fallback do
cérebro) ou uma transcrição ruim somem sem deixar rastro — por isso, quando o
Rafa avisa "você está com problema", o cérebro não tem o que consultar e responde
"está tudo OK". Este módulo dá a ele uma caixa-preta.

Desacoplado de propósito: `Telemetry` é um Protocol mínimo (`log_event`). O
`MemoryAtlasStore` o satisfaz (grava na tabela `events` do SQLite). `NullTelemetry`
é o no-op usado em testes e quando a telemetria está desligada — assim o cérebro,
o transport e a transcrição nunca dependem da store concreta.
"""

from __future__ import annotations

import os
from typing import Protocol, runtime_checkable


@runtime_checkable
class Telemetry(Protocol):
    def log_event(self, **fields: object) -> None:
        """Grava um evento estruturado. NUNCA deve levantar (não derruba o hot-path)."""
        ...


class NullTelemetry:
    """No-op. Default seguro quando não há store (testes) ou telemetria desligada."""

    def log_event(self, **fields: object) -> None:  # noqa: D401 - no-op
        return None


def telemetry_enabled() -> bool:
    return os.getenv("NEXUS_TELEMETRY_ENABLED", "true").strip().lower() in {"1", "true", "yes", "on"}


def resolve_telemetry(candidate: object | None) -> Telemetry:
    """Retorna `candidate` se ele souber gravar eventos e a flag estiver ligada;
    senão, `NullTelemetry`. Mantém os call-sites simples e à prova de None."""
    if not telemetry_enabled():
        return NullTelemetry()
    if candidate is not None and hasattr(candidate, "log_event"):
        return candidate  # type: ignore[return-value]
    return NullTelemetry()
