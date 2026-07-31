from __future__ import annotations

import re
import unicodedata


def slugify(text: str, max_len: int = 48) -> str:
    normalized = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii")
    normalized = re.sub(r"[^a-zA-Z0-9]+", "-", normalized).strip("-").lower()
    return normalized[:max_len] or "item"


def canonical_key(title: str, date: str | None = None) -> str:
    """Chave estavel por assunto+dia.

    Mesmo titulo no mesmo dia => mesma chave => atualiza em vez de duplicar.
    Dias diferentes => chaves diferentes (tarefas recorrentes nao se fundem).
    """
    base = slugify(title)
    return f"{base}|{date}" if date else base
