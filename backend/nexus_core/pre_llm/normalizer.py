from __future__ import annotations

import re
import unicodedata

from ..security import redact_text


SPACE_RE = re.compile(r"\s+")


def sanitize_text(text: str) -> str:
    return redact_text(text).strip()


def normalize_text(text: str) -> str:
    stripped = SPACE_RE.sub(" ", text).strip()
    return stripped


def fold_accents(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", text)
    return "".join(char for char in normalized if not unicodedata.combining(char))


def normalized_for_rules(text: str) -> str:
    return fold_accents(normalize_text(text)).lower()

