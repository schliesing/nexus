"""RSI Fase 0 — classificador de criticidade por EFEITO (invariantes #1, #11, #13).

Regra de ouro: criticidade é função do EFEITO de uma operação, NUNCA da confiança
auto-reportada pelo Worker nem do texto da mensagem. Confiança alta numa operação que
apaga 50 nós continua sendo crítica — por isso `confidence` JAMAIS entra aqui (#1, #11).

Analogia: não importa o quanto o pedreiro JURA que sabe o que faz; derrubar uma parede
mestra é obra séria e ponto final. A gravidade vem do que vai acontecer, não da
autoconfiança de quem propõe.

Categorias:
- `smalltalk`: efeito nulo (nenhuma mutação real).
- `rotina`: poucas mutações reversíveis, nada protegido, nada de prompt/código.
- `critico`: toca nó protegido, OU passa de `max_routine` destruições HARD, OU muda
  prompt/código. Crítico => (em produção) passa pelo overseer e pelo Maestro.
"""

from __future__ import annotations

from typing import Any, Literal

Criticality = Literal["smalltalk", "rotina", "critico"]


def classify(effect: dict[str, Any], *, max_routine: int = 3) -> Criticality:
    """Classifica um EFEITO estruturado. Recebe SÓ números/booleans (sem texto livre).

    `effect` deve conter: hard_destructive (int), soft (int), completed (int),
    protected_touched (bool), prompt_changed (bool), code_changed (bool).
    """
    if effect.get("protected_touched") or effect.get("prompt_changed") or effect.get("code_changed"):
        return "critico"
    hard = int(effect.get("hard_destructive", 0) or 0)
    if hard > max_routine:
        return "critico"
    total = hard + int(effect.get("soft", 0) or 0) + int(effect.get("completed", 0) or 0)
    if total == 0:
        return "smalltalk"
    return "rotina"


def effect_from_mutation_diff(diff: dict[str, Any]) -> dict[str, Any]:
    """Deriva o efeito ESTRUTURADO (só números/booleans) do diff de `apply_mutations`.

    Nunca extrai texto livre (labels, conteúdo) — respeita o invariante #14 (o que sai
    daqui pode alimentar o overseer, que só pode ver números). `protected_touched` marca
    a TENTATIVA de mutar um nó protegido (mesmo que tenha sido recusada): é sinal de algo
    sério tentando acontecer.
    """
    applied = diff.get("applied", {}) or {}
    soft_batch = bool(diff.get("soft_delete"))
    n_deleted = len(applied.get("deleted", []) or [])      # sempre HARD (soft vai p/ archived)
    n_archived = len(applied.get("archived", []) or [])    # soft
    n_merged = len(applied.get("merged", []) or [])
    n_completed = len(applied.get("completed", []) or [])
    hard_merged = 0 if soft_batch else n_merged
    soft_merged = n_merged if soft_batch else 0
    refused = diff.get("refused", []) or []
    protected_touched = any(r.get("reason") == "protected" for r in refused)
    return {
        "hard_destructive": n_deleted + hard_merged,
        "soft": n_archived + soft_merged,
        "completed": n_completed,
        "protected_touched": protected_touched,
        "prompt_changed": False,
        "code_changed": False,
    }
