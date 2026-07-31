"""RSI Fase A — registro central de flags (todas as arriscadas OFF por padrão).

Mantém num lugar só os interruptores das capacidades de auto-melhoria, pra ficar fácil
auditar o que está ligado. Tudo que muda comportamento autônomo nasce DESLIGADO; só liga
com decisão consciente (e, no caso do overseer, depois de calibrar).
"""

from __future__ import annotations

import os

_TRUE = {"1", "true", "yes", "on"}


def _flag(env_name: str, default: bool = False) -> bool:
    return os.getenv(env_name, "true" if default else "false").strip().lower() in _TRUE


def _int(env_name: str, default: int) -> int:
    try:
        return int(os.getenv(env_name, str(default)).strip())
    except (TypeError, ValueError):
        return default


# --- Fase A — reflexivo (tudo OFF por padrão) ---------------------------------

def reflexion_enabled() -> bool:
    """Reflexão pós-falha (1 retry reativo + varredura proativa de falhas)."""
    return _flag("NEXUS_REFLEXION_ENABLED", False)


def self_discover_enabled() -> bool:
    """Compor a abordagem antes de responder (1 chamada LLM extra; pula smalltalk)."""
    return _flag("NEXUS_SELF_DISCOVER_ENABLED", False)


def sqlite_vec_enabled() -> bool:
    """Fase 5: acelera a busca semântica com índice vetorial sqlite-vec (KNN) em vez do scan
    O(n) em Python. OFF por padrão — só compensa com o grafo grande, e cai pro scan atual se a
    extensão não carregar. Ligar: NEXUS_SQLITE_VEC_ENABLED=true."""
    return _flag("NEXUS_SQLITE_VEC_ENABLED", False)


def sleeptime_enabled() -> bool:
    """Consolidação noturna ('sonho'): varre o dia e gera auto-observações."""
    return _flag("NEXUS_SLEEPTIME_ENABLED", False)


def sleeptime_hour() -> int:
    """Hora local (0-23) em que o sleep-time roda. Default 3h da manhã."""
    return _int("NEXUS_SLEEPTIME_HOUR", 3)


# --- CB-2 — auto-pausa por degradação ----------------------------------------

def degraded_pause_threshold() -> int:
    return _int("NEXUS_DEGRADED_PAUSE_THRESHOLD", 5)


def degraded_pause_window_min() -> int:
    return _int("NEXUS_DEGRADED_PAUSE_WINDOW_MIN", 10)


# --- Fase B — skill library + promptbreeder + MAD (tudo OFF por padrão) -------

def skill_library_enabled() -> bool:
    """Biblioteca de skills: store/retrieve. A SÍNTESE/execução de skill nova exige
    worker-host + sandbox validados — esta flag só destrava store/retrieve seguros."""
    return _flag("NEXUS_SKILL_LIBRARY_ENABLED", False)


def promptbreeder_enabled() -> bool:
    """Evolução de prompts. PROPOR variante é seguro; APLICAR é crítico → Maestro."""
    return _flag("NEXUS_PROMPTBREEDER_ENABLED", False)


def mad_enabled() -> bool:
    """Multi-Agent Debate (MiniMax × Gemini). Só para decisões críticas."""
    return _flag("NEXUS_MAD_ENABLED", False)


def embed_url() -> str:
    """Endpoint Ollama para embeddings (nomic-embed-text). Vazio = sem embedder
    (a skill library cai pra recuperação lexical, sem dependência externa)."""
    return os.getenv("NEXUS_EMBED_URL", "").strip()


def embed_model() -> str:
    return os.getenv("NEXUS_EMBED_MODEL", "nomic-embed-text").strip()


# --- Fase C — darwinista (auto-edição) — tudo OFF; liga por ÚLTIMO ------------

def self_edit_enabled() -> bool:
    """Auto-edição de código. PROPOR diff é o máximo que roda no container; APLICAR é
    SEMPRE crítico e acontece no worker-host após Maestro. Default OFF."""
    return _flag("NEXUS_SELF_EDIT_ENABLED", False)


def echo_enabled() -> bool:
    """ECHO hindsight replay. Lições sintéticas só promovem com confirmação EXTERNA
    do Rafa. Default OFF."""
    return _flag("NEXUS_ECHO_ENABLED", False)


# --- Memória Relevante (RAG) — recuperação por relevância no fluxo de resposta ---

def memory_rag_enabled() -> bool:
    """Recupera memórias por RELEVÂNCIA à mensagem (com conteúdo) e injeta no contexto
    do cérebro. Faz o Nexus 'ligar os pontos' sem o Rafa reexplicar. Seguro (só leitura)."""
    return _flag("NEXUS_MEMORY_RAG_ENABLED", False)
