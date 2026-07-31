from __future__ import annotations

import json
from dataclasses import dataclass, field

from ..rsi.telemetry import NullTelemetry, Telemetry, resolve_telemetry
from .context import BrainContext
from .prompt import build_system_prompt, build_user_prompt
from .schema import BrainDecision
from .transport import ChatClient, build_chat_client_from_env


@dataclass
class NexusBrain:
    """O cerebro do Nexus: le a mensagem com contexto e decide TUDO numa chamada.

    Inverte o controle antigo (regras decidiam, LLM enfeitava): aqui o LLM
    decide tipo, resposta, conexoes de grafo, lembretes e insights. Os scripts
    deterministicos viram apenas dicas de contexto e executores da decisao.
    """

    client: ChatClient | None = None
    max_tokens: int = 3200
    telemetry: Telemetry = field(default_factory=NullTelemetry)
    store: object | None = None  # atlas p/ ler o prompt EVOLUÍDO (promptbreeder). None => padrão.

    def __post_init__(self) -> None:
        self.telemetry = resolve_telemetry(self.telemetry)
        if self.client is None:
            self.client = build_chat_client_from_env(telemetry=self.telemetry)

    def think(self, context: BrainContext) -> BrainDecision:
        from ..rsi.config import reflexion_enabled, self_discover_enabled

        system = build_system_prompt(self.store)
        user = build_user_prompt(context)

        # Self-Discover (Fase A, OFF por padrão): compõe um plano de raciocínio antes de
        # responder. Pula smalltalk por dentro. Se falhar, segue sem o plano (não bloqueia).
        if self_discover_enabled():
            from ..rsi.self_discover import compose_approach
            scaffold = compose_approach(context.message_text, self.client)
            if scaffold:
                user = f"{user}\n\n[PLANO DE RACIOCÍNIO sugerido — pense seguindo estes passos]\n{scaffold}"

        # Rede: o transport não conseguiu falar com nenhum provider.
        try:
            raw = self.client.complete(system, user, max_tokens=self.max_tokens)
        except Exception as exc:  # pragma: no cover - network guard
            # ISTO é o "soluço" do Rafa — agora gravado, não mais silencioso.
            self.telemetry.log_event(
                event_type="brain.degraded", component="brain", site="reactive",
                ok=0, used_fallback=1, severity="error", error_type=type(exc).__name__,
                details={"phase": "network"},
            )
            return _fallback_decision(context, reason=type(exc).__name__)
        # Parse: respondeu, mas o JSON veio quebrado.
        try:
            return _parse_decision(raw)
        except Exception as exc:  # pragma: no cover - parse guard
            self.telemetry.log_event(
                event_type="brain.parse_dirty", component="brain", site="reactive",
                ok=0, parse_clean=0, severity="error", error_type=type(exc).__name__,
                details={"phase": "parse"},
            )
            # Reflexion reativo (Fase A, OFF por padrão): UM retry com dica corretiva
            # antes de degradar. Hard-cap 1 — se não salvar, cai no fallback honesto.
            if reflexion_enabled():
                from ..rsi.reflexion import reactive_retry_hint
                try:
                    raw2 = self.client.complete(
                        system, f"{user}\n\n{reactive_retry_hint()}", max_tokens=self.max_tokens
                    )
                    decision = _parse_decision(raw2)
                    self.telemetry.log_event(
                        event_type="brain.reflexion_recovered", component="brain", site="reactive",
                        ok=1, severity="info",
                    )
                    return decision
                except Exception:
                    pass  # retry não salvou: degrada normalmente
            return _fallback_decision(context, reason=type(exc).__name__)


def _parse_decision(raw: str) -> BrainDecision:
    return BrainDecision.model_validate_json(_strip_json_fence(raw))


def _strip_json_fence(text: str) -> str:
    stripped = text.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        stripped = "\n".join(lines).strip()
    # Be forgiving: pull the first {...} block if extra prose slipped in.
    if not stripped.startswith("{"):
        start = stripped.find("{")
        end = stripped.rfind("}")
        if start != -1 and end != -1 and end > start:
            stripped = stripped[start : end + 1]
    # Validate it parses as JSON before handing to pydantic for a clearer error.
    json.loads(stripped)
    return stripped


def _fallback_decision(context: BrainContext, reason: str) -> BrainDecision:
    """Never leave Rafa hanging: a warm, honest reply if the LLM is unreachable."""
    return BrainDecision(
        reply=(
            "Tô aqui, Rafa, mas tive um soluço pra pensar nessa agora. "
            "Manda de novo daqui a pouco que eu te respondo direito."
        ),
        intent="conversation",
        should_remember=False,
        confidence=0.0,
    )
