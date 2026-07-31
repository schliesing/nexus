"""RSI Fase B — Multi-Agent Debate (MiniMax × Gemini) para decisões CRÍTICAS.

Antes de uma decisão séria, em vez de confiar num modelo só, dois modelos debatem:
o PROPONENTE (MiniMax) dá uma resposta, o DESAFIANTE (Gemini, independente) tenta
refutar, e o proponente revisa. No fim sabemos se houve CONVERGÊNCIA ou se restou
divergência (sinal pra escalar ao Maestro).

Analogia: antes de assinar embaixo, você pede pra um colega cético tentar achar
buraco. Se mesmo ele concorda, a decisão é mais sólida; se ele continua achando
problema, melhor um humano olhar.

Só LLM calls — não executa nada. Gated por NEXUS_MAD_ENABLED no chamador.
"""

from __future__ import annotations

import re
from typing import Any

from ..security import redact_text

_PROPOSER_SYSTEM = (
    "Você decide uma questão crítica com cuidado. Responda de forma objetiva e justifique "
    "em 1-2 frases. Se receber uma crítica, revise honestamente — concorde com o que for "
    "procedente e corrija; não defenda erro por orgulho."
)

_CHALLENGER_SYSTEM = (
    "Você é um revisor CÉTICO e independente. Sua função é tentar REFUTAR a proposta: aponte "
    "riscos, premissas falsas e efeitos colaterais. Se a proposta for sólida, diga claramente "
    "'CONCORDO' no começo. Se houver problema real, comece com 'DISCORDO' e explique em 1-2 frases."
)

_AGREE_RE = re.compile(r"\bCONCORDO\b", re.IGNORECASE)
_DISAGREE_RE = re.compile(r"\bDISCORDO\b", re.IGNORECASE)


def debate(
    question: str, proposer: Any, challenger: Any, *, rounds: int = 2, max_tokens: int = 600
) -> dict:
    """Roda o debate. Retorna {answer, converged, transcript, rounds_used}.

    `converged=True` se o desafiante parar de discordar. Em erro de LLM, devolve o
    melhor estado alcançado e `converged=False` (fail-safe: na dúvida, não converge →
    o chamador escala pro Maestro).
    """
    # Entrada UNTRUSTED (invariantes #13/#14): redige segredos/PII ANTES de ir aos LLMs — a
    # defesa mora DENTRO da função, não na disciplina de quem chama (mesmo padrão do self_discover).
    question = redact_text(question or "")
    transcript: list[dict] = []
    try:
        answer = proposer.complete(_PROPOSER_SYSTEM, question, max_tokens=max_tokens).strip()
    except Exception as exc:
        return {"answer": None, "converged": False, "transcript": transcript,
                "rounds_used": 0, "error": type(exc).__name__}
    transcript.append({"role": "proposer", "text": answer})

    converged = False
    used = 0
    for _ in range(max(1, rounds)):
        used += 1
        critique_input = f"QUESTÃO:\n{question}\n\nPROPOSTA ATUAL:\n{answer}"
        try:
            critique = challenger.complete(_CHALLENGER_SYSTEM, critique_input, max_tokens=max_tokens).strip()
        except Exception as exc:
            return {"answer": answer, "converged": False, "transcript": transcript,
                    "rounds_used": used, "error": type(exc).__name__}
        transcript.append({"role": "challenger", "text": critique})

        if _AGREE_RE.search(critique) and not _DISAGREE_RE.search(critique):
            converged = True
            break

        revise_input = (
            f"QUESTÃO:\n{question}\n\nSUA PROPOSTA:\n{answer}\n\n"
            f"CRÍTICA DO REVISOR:\n{critique}\n\nRevise sua resposta levando a crítica a sério."
        )
        try:
            answer = proposer.complete(_PROPOSER_SYSTEM, revise_input, max_tokens=max_tokens).strip()
        except Exception as exc:
            return {"answer": answer, "converged": False, "transcript": transcript,
                    "rounds_used": used, "error": type(exc).__name__}
        transcript.append({"role": "proposer", "text": answer})

    return {"answer": answer, "converged": converged, "transcript": transcript, "rounds_used": used}
