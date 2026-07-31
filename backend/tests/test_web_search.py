"""Fase 6 — busca na web (Gemini grounding). Testa a DEGRADAÇÃO GRACIOSA do cliente sem tocar
a rede: flag off / sem chave / query vazia retornam None ANTES de qualquer requisição."""

from __future__ import annotations

from nexus_core.web.search import web_search, web_search_enabled


def test_disabled_by_default(monkeypatch):
    monkeypatch.delenv("NEXUS_WEB_SEARCH_ENABLED", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "x" * 40)
    assert web_search_enabled() is False  # flag off => off mesmo com chave


def test_needs_key(monkeypatch):
    monkeypatch.setenv("NEXUS_WEB_SEARCH_ENABLED", "true")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert web_search_enabled() is False  # sem chave => off


def test_enabled_when_flag_and_key(monkeypatch):
    monkeypatch.setenv("NEXUS_WEB_SEARCH_ENABLED", "true")
    monkeypatch.setenv("GEMINI_API_KEY", "x" * 40)
    assert web_search_enabled() is True


def test_returns_none_when_disabled(monkeypatch):
    # flag off => não toca a rede, retorna None (se tocasse, o teste penduraria/falharia)
    monkeypatch.setenv("NEXUS_WEB_SEARCH_ENABLED", "false")
    monkeypatch.setenv("GEMINI_API_KEY", "x" * 40)
    assert web_search("o que e PNCP") is None


def test_returns_none_without_key(monkeypatch):
    monkeypatch.setenv("NEXUS_WEB_SEARCH_ENABLED", "true")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert web_search("qualquer coisa") is None


def test_returns_none_on_empty_query(monkeypatch):
    monkeypatch.setenv("NEXUS_WEB_SEARCH_ENABLED", "true")
    monkeypatch.setenv("GEMINI_API_KEY", "x" * 40)
    assert web_search("") is None
    assert web_search("   ") is None


def test_brain_decision_defaults():
    """Schema novo não quebra o default: web_search None, info_class personal."""
    from nexus_core.brain.schema import BrainDecision, MemoryOut

    d = BrainDecision(reply="oi")
    assert d.web_search is None
    m = MemoryOut(label="x")
    assert m.info_class == "personal"
