from __future__ import annotations

import hashlib

from .reminders import DueReminder


def humanized_nudge(due: DueReminder) -> str:
    """Cutucada humanizada e variada, no tom proximo do Nexus.

    Varia a frase de forma estavel (hash do id+lead) para nao soar repetitivo.
    """
    label = due.label.strip().rstrip(".")
    when = due.due_at.strftime("%H:%M")
    minutes = due.lead_minutes

    if minutes == 0:
        options = [
            f"Chegou a hora, Rafa: {label}. Bora! 💪",
            f"É agora, Rafa — {label}. Vamo que vamo!",
            f"Tá na hora de {label}, Rafa. Partiu!",
        ]
    elif minutes <= 15:
        options = [
            f"Faltam {minutes} min pra {label} ({when}), Rafa. Já se prepara aí!",
            f"Ó, Rafa: {label} é daqui a {minutes} minutinhos ({when}). Bora se ajeitar.",
            f"Reta final — {label} às {when}, faltam {minutes} min. Cola lá!",
        ]
    elif minutes <= 30:
        options = [
            f"E aí, Rafa? Daqui a {minutes} min é {label} ({when}). Vamos nessa?",
            f"Lembrete: {label} às {when}, faltam {minutes} min. Já vai começando a fechar as coisas.",
            f"Meia voltinha, Rafa — {label} em {minutes} min ({when}).",
        ]
    else:
        options = [
            f"Rafa, daqui a {minutes} min tem {label} ({when}). Deixei aqui pra não te pegar de surpresa.",
            f"Heads up: {label} marcado pras {when}, faltam {minutes} min.",
            f"Lembra do {label}? É às {when}, daqui a {minutes} min. Tô de olho.",
        ]
    seed = f"{due.reminder_id}:{minutes}".encode("utf-8")
    index = int.from_bytes(hashlib.sha256(seed).digest()[:4], "big") % len(options)
    return options[index]
