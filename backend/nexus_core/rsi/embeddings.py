"""RSI Fase B — embeddings para a biblioteca de skills (com degradação graciosa).

A skill library recupera por SIMILARIDADE. Se houver um endpoint Ollama com
`nomic-embed-text`, usamos vetores reais (cosseno). Se NÃO houver (default),
caímos numa recuperação LEXICAL (sobreposição de tokens) — sem dependência
externa nem extensão nativa de SQLite. O número de skills é modesto, então o
cosseno em Python puro é mais que suficiente; nada de sqlite-vec.

Princípio: NUNCA derruba o chamador. Embedder fora do ar => `embed` retorna None
e a recuperação usa o fallback lexical.
"""

from __future__ import annotations

import json
import math
import re
import urllib.error
import urllib.request
from typing import Any, Protocol
from urllib.parse import urlparse

from . import config

_TOKEN_RE = re.compile(r"[0-9a-zà-ú]+", re.IGNORECASE | re.UNICODE)
# Allowlist anti-SSRF: o embedder só fala com Ollama local/da rede docker, nunca host externo.
_ALLOWED_EMBED_HOSTS = {"localhost", "127.0.0.1", "::1", "ollama", "host.docker.internal"}


class Embedder(Protocol):
    def embed(self, text: str) -> list[float] | None:  # pragma: no cover - protocolo
        ...


class OllamaEmbedder:
    """Cliente HTTP simples para `POST {url}/api/embeddings`. Retorna None em falha."""

    def __init__(self, url: str, model: str, *, timeout_seconds: int = 10) -> None:
        self.url = url.rstrip("/")
        self.model = model
        self.timeout_seconds = timeout_seconds

    def embed(self, text: str) -> list[float] | None:
        # keep_alive mantém o modelo carregado entre buscas — sem isso, cada chamada após
        # ~5min de ócio paga um cold start (segundos) e pode estourar o timeout (cai no lexical).
        body = json.dumps({"model": self.model, "prompt": text[:8000], "keep_alive": "30m"}).encode("utf-8")
        request = urllib.request.Request(
            f"{self.url}/api/embeddings",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except Exception:
            return None  # embedder opcional: sem ele, o chamador usa fallback lexical
        vector = payload.get("embedding")
        if isinstance(vector, list) and vector and all(isinstance(x, (int, float)) for x in vector):
            return [float(x) for x in vector]
        return None


def build_embedder_from_env() -> Embedder | None:
    """OllamaEmbedder se NEXUS_EMBED_URL for válida e local; senão None (modo lexical).

    Anti-SSRF: recusa esquemas que não sejam http/https e hosts fora da allowlist —
    o embedder nunca deve virar um canal pra alcançar serviços internos arbitrários.
    """
    url = config.embed_url()
    if not url:
        return None
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or parsed.hostname not in _ALLOWED_EMBED_HOSTS:
        return None
    return OllamaEmbedder(url, config.embed_model())


def cosine(a: list[float], b: list[float]) -> float:
    """Similaridade de cosseno. 0.0 se vazios/incompatíveis (nunca levanta)."""
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def _tokens(text: str) -> set[str]:
    return {t.lower() for t in _TOKEN_RE.findall(text or "") if len(t) > 2}


def lexical_overlap(query: str, text: str) -> float:
    """Jaccard de tokens (fallback quando não há embeddings). 0.0..1.0."""
    q, t = _tokens(query), _tokens(text)
    if not q or not t:
        return 0.0
    return len(q & t) / len(q | t)


def to_json(vector: list[float] | None) -> str | None:
    return json.dumps(vector) if vector else None


def from_json(raw: Any) -> list[float] | None:
    if not raw:
        return None
    try:
        vector = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if isinstance(vector, list) and all(
        isinstance(x, (int, float)) and not isinstance(x, bool) for x in vector
    ):
        return [float(x) for x in vector]
    return None
