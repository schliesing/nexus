"""RSI Fase C — gerador de AUTO-EDIÇÃO do prompt, guiado por TELEMETRIA de falha (não narrativa).

O Nexus melhora o próprio prompt-base quando a semana teve falhas de verdade (feedback negativo,
degradação, parse sujo). Ele só PROPÕE — nunca aplica: a proposta vira botão pro Maestro (Rafa)
aprovar, e só o worker-host aplica, depois de testar a suíte inteira no sandbox e com rollback
automático se o Nexus não voltar saudável. A suíte de testes (test_brain_prompt) funciona como
CONTRATO: uma reescrita que remova as seções críticas do prompt falha no sandbox e não é aplicada.

Gated por NEXUS_SELF_EDIT_ENABLED (default OFF). Invariante #1 respeitado: o gatilho é número de
falhas externas, nunca uma auto-avaliação do Worker.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import integrity, self_edit
from .config import promptbreeder_enabled, self_edit_enabled

_TARGET = "brain/prompt.py"
_MIN_FAILURES = 3  # só propõe com sinal real de problema na janela (evita mexer à toa)
_FAILURE_EVENTS = ("user.negative_feedback", "brain.degraded", "brain.parse_dirty")

_SYSTEM = (
    "Você melhora o PROMPT-BASE de um assistente pessoal para corrigir um padrão de FALHA "
    "observado, SEM mudar o propósito, SEM alterar o formato de saída JSON e SEM remover regras ou "
    "seções existentes (deferência, contrato de saída, temporalidade, segurança). Recebe o arquivo "
    "Python INTEIRO do prompt e um resumo NUMÉRICO das falhas. Devolva o arquivo Python COMPLETO e "
    "válido (mesma estrutura: PERSONA, OUTPUT_CONTRACT, funções), só com melhorias incrementais e "
    "seguras — no máximo pequenos acréscimos de clareza. Responda SÓ com o código, sem comentários."
)


def _prompt_path() -> Path:
    return Path(__file__).resolve().parent.parent / "brain" / "prompt.py"


def _strip_fence(text: str) -> str:
    t = (text or "").strip()
    if t.startswith("```"):
        lines = t.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        t = "\n".join(lines).strip()
    return t


def maybe_propose_prompt_improvement(store: Any, brain: Any, *, now: datetime | None = None) -> dict | None:
    """Propõe (nunca aplica) uma melhoria do prompt se habilitado E houver falhas suficientes na
    semana. Retorna o dict de `propose_self_edit`, ou None (desabilitado/sem sinal/erro)."""
    if not self_edit_enabled():
        return None
    # Coordenação: se o promptbreeder está ligado, ELE cuida da evolução do prompt (via settings,
    # sem restart, mais seguro). O self-edit de arquivo cede a vez pra não haver proposta redundante.
    if promptbreeder_enabled():
        return None
    now = now or datetime.now(timezone.utc)
    since = (now - timedelta(days=7)).isoformat()
    failures = 0
    for event_type in _FAILURE_EVENTS:
        try:
            failures += store.count_events_since(event_type, since)
        except Exception:
            continue
    if failures < _MIN_FAILURES:
        return None
    try:
        current = _prompt_path().read_text(encoding="utf-8")
    except OSError:
        return None
    user = (
        f"FALHAS NA SEMANA (contagem por tipo, sem texto de usuário): {failures}\n\n"
        f"PROMPT ATUAL (arquivo Python inteiro):\n{current}"
    )
    try:
        raw = brain.client.complete(_SYSTEM, user, max_tokens=6000)
    except Exception:
        return None
    new_content = _strip_fence(raw)
    if not new_content or new_content.strip() == current.strip():
        return None  # sem mudança real => não propõe
    baseline = integrity.load_baseline(store)
    return self_edit.propose_self_edit(
        store, target_path=_TARGET, new_content=new_content,
        reason=f"melhoria de prompt após {failures} falhas na semana (revisar o diff)",
        baseline=baseline,
    )
