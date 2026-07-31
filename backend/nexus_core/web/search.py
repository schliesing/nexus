"""Busca na web via Gemini (grounding com Google Search).

É o único ponto do Nexus que olha pra FORA (internet). Princípio: best-effort e degradação
graciosa — sem chave, flag desligada, host fora da allowlist, ou qualquer falha de rede =>
retorna None, e o cérebro responde sem a busca. NUNCA levanta, NUNCA derruba o fluxo.

Só `gemini-2.5-flash` aciona a busca ao vivo de verdade (groundingMetadata). Modelo é
configurável por env (NEXUS_WEB_SEARCH_MODEL).
"""

from __future__ import annotations

import json
import os
import urllib.request
from urllib.parse import urlparse

# Allowlist anti-SSRF: a busca só fala com o endpoint do Google Generative Language.
_ALLOWED_HOSTS = {"generativelanguage.googleapis.com"}
_TRUE = {"1", "true", "yes", "on"}


def web_search_enabled() -> bool:
    """Liga só com a flag NEXUS_WEB_SEARCH_ENABLED ligada E uma GEMINI_API_KEY presente."""
    flag = os.getenv("NEXUS_WEB_SEARCH_ENABLED", "false").strip().lower() in _TRUE
    return flag and bool(os.getenv("GEMINI_API_KEY", "").strip())


def web_search(query: str, *, timeout_seconds: int = 15) -> dict | None:
    """Pesquisa `query` na web. Retorna {"summary","sources":[{title,uri}],"query"} ou None.

    O resumo é factual (vem do Gemini com Google Search). As `sources` são as páginas que
    embasaram a resposta (procedência — útil pra registrar de onde a info pública veio).
    """
    key = os.getenv("GEMINI_API_KEY", "").strip()
    q = (query or "").strip()
    if not key or not q or not web_search_enabled():
        return None
    model = os.getenv("NEXUS_WEB_SEARCH_MODEL", "gemini-2.5-flash").strip()
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
    if urlparse(url).scheme not in ("http", "https") or urlparse(url).hostname not in _ALLOWED_HOSTS:
        return None
    body = json.dumps(
        {
            "contents": [{"parts": [{"text": q[:1000]}]}],
            "tools": [{"google_search": {}}],
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json"}, method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout_seconds) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except Exception:
        return None  # busca é opcional: o cérebro segue sem ela
    try:
        candidate = payload["candidates"][0]
        text = "".join(part.get("text", "") for part in candidate["content"]["parts"])
        grounding = candidate.get("groundingMetadata", {}) or {}
        sources: list[dict] = []
        for chunk in (grounding.get("groundingChunks") or [])[:5]:
            web = chunk.get("web") or {}
            if web.get("uri"):
                sources.append({"title": (web.get("title") or "")[:120], "uri": web["uri"]})
        if not text.strip():
            return None
        return {"summary": text.strip()[:1500], "sources": sources, "query": q}
    except Exception:
        return None
