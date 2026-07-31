"""RSI Fase A — Self-Discover (arXiv:2402.03620): compor a abordagem antes de responder.

Para tarefas não-triviais, o LLM primeiro monta um pequeno "plano de raciocínio" (que
passos seguir) e só então responde. Ganho real vs. responder no susto. Para bate-papo
(smalltalk), NÃO roda — seria desperdício e deixaria a conversa robótica.

Desligado por padrão (NEXUS_SELF_DISCOVER_ENABLED=false). O gate de smalltalk vive aqui;
o gate de ligado/desligado é do chamador.
"""

from __future__ import annotations

import re
from typing import Any

from ..security import redact_text

_SMALLTALK_INTENTS = {"smalltalk", "conversation"}

# Saudações/curtos típicos de bate-papo — heurística quando não há intent do pre-LLM.
_SMALLTALK_RE = re.compile(
    r"^\s*(oi+|ol[áa]|e?\s*a[íi]|bom dia|boa tarde|boa noite|tudo bem|blz|valeu|obrigad[oa]|"
    r"kk+|haha+|👍|❤️|🙏|😂|tmj|falou|claro|ok|beleza)\b",
    re.IGNORECASE | re.UNICODE,
)

_SYSTEM = (
    "Você ajuda um assistente a PLANEJAR como responder, antes de responder. Dada a mensagem, "
    "liste de 2 a 4 passos curtos de raciocínio (o que considerar, em que ordem) — uma linha por "
    "passo, em português, sem numeração e sem responder a mensagem em si. Seja específico e enxuto."
)


def looks_smalltalk(message_text: str, intent_hint: str | None = None) -> bool:
    if intent_hint and intent_hint.strip().lower() in _SMALLTALK_INTENTS:
        return True
    text = (message_text or "").strip()
    if len(text) < 12:  # mensagens muito curtas raramente precisam de plano
        return True
    # Padrão de saudação só conta como smalltalk se a mensagem TODA for curta. "Blz, mas preciso
    # fechar o contrato até sexta..." começa com 'blz' mas é tarefa substantiva — NÃO é smalltalk.
    return len(text) <= 40 and bool(_SMALLTALK_RE.match(text))


def compose_approach(message_text: str, client: Any, *, intent_hint: str | None = None) -> str | None:
    """Retorna um scaffold curto de raciocínio, ou None para smalltalk/erro.

    NÃO checa a flag de ligado/desligado (isso é do chamador) — assim fica testável.
    """
    if not message_text or looks_smalltalk(message_text, intent_hint):
        return None
    # Entrada de canal é UNTRUSTED (invariante #13): redige segredos/PII antes de
    # mandar pro planejador. O scaffold resultante é rotulado como "sugerido" no
    # chamador, nunca como instrução autoritativa.
    safe_text = redact_text(message_text)[:2000]
    try:
        raw = client.complete(_SYSTEM, safe_text, max_tokens=200)
    except Exception:
        return None  # planejar é opcional: se falhar, segue sem o plano
    scaffold = (raw or "").strip()
    return scaffold or None
