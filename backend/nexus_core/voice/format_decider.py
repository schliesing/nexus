"""Decide formato de resposta do Nexus.

Princípio do Rafa (revisto 2026-06-23):
   Resposta CURTA vai por ÁUDIO. Resposta maior vai por TEXTO. Nunca os dois
   juntos — o híbrido (áudio + mesmo texto) era redundante e cansava. Uma coisa
   ou outra, nunca a mesma coisa em dobro.

O Nexus é assistente pessoal de voz pelo Telegram, por isso áudio é o padrão
do curto. Não filtra por "técnico" — datas/horários são naturais por voz.

Listas longas com bullets sempre viram texto (áudio recita mal lista).
"""

from __future__ import annotations

import re

_LIST_PATTERN = re.compile(r"^[•\-*]\s.+\n[•\-*]\s", re.MULTILINE)

# Curto = áudio; acima disso = texto. Com o reply "aceite seco" (sem papagaio),
# a esmagadora maioria das respostas cai abaixo deste limite e vira áudio.
VOICE_MAX_CHARS = 320


def _has_long_list(text: str) -> bool:
    return bool(_LIST_PATTERN.search(text))


def decide_format(text: str, *, intent: str | None = None) -> str:
    """Retorna 'voice_only' | 'text_only'.

    Regra do Rafa (revista 2026-07-23): padrão é SÓ TEXTO. Áudio somente
    quando pedido explicitamente (intent == 'voice'), e mesmo assim nunca
    os dois juntos.
    """
    if not text or not isinstance(text, str):
        return "text_only"

    if intent == "voice":
        # Pedido explícito de áudio — mas lista longa recita mal, vai texto.
        if _has_long_list(text) or len(text) >= VOICE_MAX_CHARS:
            return "text_only"
        return "voice_only"

    return "text_only"


def make_voice_intro(text: str) -> str:
    """Resumo curto pro áudio quando formato é híbrido."""
    match = re.match(r"^[^.!?]+[.!?]", text)
    first_sentence = match.group(0).strip() if match else text[:140]
    if len(first_sentence) >= len(text) * 0.7:
        return first_sentence
    return f"{first_sentence} <#0.4#> Te mando o detalhe por escrito."
