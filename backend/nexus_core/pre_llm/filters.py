from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

from .normalizer import normalized_for_rules


LOW_SIGNAL_WORDS = {
    "bom",
    "boa",
    "dia",
    "blz",
    "beleza",
    "eai",
    "eae",
    "fala",
    "hello",
    "hey",
    "hi",
    "nao",
    "não",
    "noite",
    "obrigada",
    "obrigado",
    "oi",
    "ok",
    "ola",
    "olá",
    "opa",
    "sim",
    "start",
    "tarde",
    "valeu",
}
WORD_RE = re.compile(r"[A-Za-zÀ-ÿ0-9]+")


def message_fingerprint(user_id: str, text: str) -> str:
    normalized = normalized_for_rules(text)
    raw = f"{user_id}:{normalized}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def is_low_signal(text: str) -> bool:
    normalized = normalized_for_rules(text)
    normalized = normalized.strip(" /!?.")
    words = WORD_RE.findall(normalized)
    if not words:
        return True
    if len(words) <= 2 and all(word in LOW_SIGNAL_WORDS for word in words):
        return True
    return False


@dataclass
class DeduplicationFilter:
    seen: set[str] = field(default_factory=set)

    def is_duplicate(self, user_id: str, text: str) -> bool:
        fingerprint = message_fingerprint(user_id, text)
        if fingerprint in self.seen:
            return True
        self.seen.add(fingerprint)
        return False
