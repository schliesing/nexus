from __future__ import annotations

from .normalizer import normalized_for_rules
from .types import Classification, InformationType


def classify_text(text: str) -> Classification:
    normalized = normalized_for_rules(text)
    reasons: list[str] = []

    if any(token in normalized for token in ("me lembra", "lembra de", "lembrar", "lembrete")):
        reasons.append("reminder_keyword")
        return Classification(InformationType.REMINDER, 0.93, reasons)

    if normalized.startswith("ideia:") or any(token in normalized for token in ("seria interessante", "poderia ser")):
        reasons.append("idea_keyword")
        return Classification(InformationType.IDEA, 0.9, reasons)

    has_date = "20" in normalized or "amanha" in normalized or "hoje" in normalized
    has_time = ":" in normalized
    if any(token in normalized for token in ("evento:", "reuniao", "reunião", "call", "agenda")) and has_date and has_time:
        reasons.append("event_keyword_with_datetime")
        return Classification(InformationType.EVENT, 0.91, reasons)

    if any(token in normalized for token in ("preciso", "tarefa:", "fazer", "revisar", "enviar", "criar", "resolver")):
        reasons.append("task_keyword")
        return Classification(InformationType.TASK, 0.88, reasons)

    if "ideia" in normalized or "poderia" in normalized:
        reasons.append("idea_keyword")
        return Classification(InformationType.IDEA, 0.9, reasons)

    if any(token in normalized for token in ("status", "andamento", "progresso", "bloqueio")):
        reasons.append("project_update_keyword")
        return Classification(InformationType.PROJECT_UPDATE, 0.82, reasons)

    if normalized.endswith("?") or normalized.startswith(("como ", "quando ", "qual ", "o que ")):
        reasons.append("question_shape")
        return Classification(InformationType.QUESTION, 0.78, reasons)

    return Classification(InformationType.UNKNOWN, 0.34, ["no_rule_matched"])
