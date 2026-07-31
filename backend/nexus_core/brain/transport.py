from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Protocol

from ..rsi.telemetry import NullTelemetry, Telemetry, resolve_telemetry


class ChatClient(Protocol):
    def complete(self, system: str, user: str, *, max_tokens: int = 2000) -> str:
        """Return raw assistant text (expected to be JSON for the brain)."""
        raise NotImplementedError


@dataclass(frozen=True)
class MiniMaxChatClient:
    """Cerebro principal do Nexus via MiniMax-M3 (Anthropic Messages API).

    Provado estavel no VPS (~1s de latencia). Reusa o mesmo endpoint que o
    provider de julgamento, mas com prompt conversacional rico.
    """

    model: str = "MiniMax-M3"
    base_url: str = "https://api.minimax.io/anthropic"
    api_key_env: str = "MINIMAX_API_KEY"
    timeout_seconds: int = 90
    temperature: float = 0.2

    def complete(self, system: str, user: str, *, max_tokens: int = 2000) -> str:
        api_key = os.getenv(self.api_key_env, "").strip()
        if not api_key:
            raise RuntimeError(f"{self.api_key_env} is required for the Nexus brain")
        body = {
            "model": self.model,
            "max_tokens": max_tokens,
            "temperature": self.temperature,
            "system": system,
            "messages": [{"role": "user", "content": user}],
        }
        url = _messages_url(self.base_url)
        request = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:800]
            raise RuntimeError(f"MiniMax brain HTTP {exc.code}: {detail}") from exc
        base_resp = payload.get("base_resp") or {}
        if base_resp.get("status_code") not in (None, 0):
            raise RuntimeError(f"MiniMax brain error: {base_resp}")
        parts = [item.get("text", "") for item in payload.get("content") or [] if item.get("type") == "text"]
        text = "\n".join(parts).strip()
        if not text:
            raise RuntimeError(f"MiniMax brain returned no text: {payload}")
        return text


def _messages_url(base_url: str) -> str:
    normalized = base_url.rstrip("/")
    if normalized.endswith("/anthropic"):
        return f"{normalized}/v1/messages"
    if normalized.endswith("/v1"):
        return f"{normalized}/messages"
    return f"{normalized}/anthropic/v1/messages"


@dataclass(frozen=True)
class GeminiChatClient:
    """Fallback brain via Gemini 3.5 Flash (Google Generative Language API).

    Used by FallbackChatClient when MiniMax-M3 errors or times out.
    """

    model: str = "gemini-3.5-flash"
    base_url: str = "https://generativelanguage.googleapis.com/v1beta/models"
    api_key_env: str = "GEMINI_API_KEY"
    timeout_seconds: int = 90
    temperature: float = 0.2

    def complete(self, system: str, user: str, *, max_tokens: int = 2000) -> str:
        api_key = os.getenv(self.api_key_env, "").strip()
        if not api_key:
            raise RuntimeError(f"{self.api_key_env} is required for Gemini fallback")
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {
                "temperature": self.temperature,
                "maxOutputTokens": max_tokens,
            },
        }
        url = f"{self.base_url.rstrip('/')}/{self.model}:generateContent"
        request = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:800]
            raise RuntimeError(f"Gemini fallback HTTP {exc.code}: {detail}") from exc
        candidates = payload.get("candidates") or []
        if not candidates:
            raise RuntimeError(f"Gemini fallback returned no candidates: {payload}")
        parts = candidates[0].get("content", {}).get("parts") or []
        text = "\n".join(part.get("text", "") for part in parts).strip()
        if not text:
            raise RuntimeError(f"Gemini fallback returned empty text: {payload}")
        return text


@dataclass(frozen=True)
class TelemetryChatClient:
    """Envolve um ChatClient e cronometra/registra cada chamada (RSI Fase 0).

    Composição (os clientes concretos são frozen). Emite `llm.call` com latência,
    provider, model e `ok`. Em erro, registra e RE-LEVANTA — o FallbackChatClient
    ainda precisa ver a exceção pra acionar o fallback.
    """

    inner: ChatClient
    provider: str
    model: str
    telemetry: Telemetry = field(default_factory=NullTelemetry)
    site: str = "reactive"

    def complete(self, system: str, user: str, *, max_tokens: int = 2000) -> str:
        start = time.monotonic()
        try:
            text = self.inner.complete(system, user, max_tokens=max_tokens)
        except Exception as exc:
            self.telemetry.log_event(
                event_type="llm.call", component="transport", site=self.site,
                provider=self.provider, model=self.model, ok=0, severity="warning",
                latency_ms=(time.monotonic() - start) * 1000.0,
                error_type=type(exc).__name__,
            )
            raise
        self.telemetry.log_event(
            event_type="llm.call", component="transport", site=self.site,
            provider=self.provider, model=self.model, ok=1,
            latency_ms=(time.monotonic() - start) * 1000.0,
        )
        return text


@dataclass(frozen=True)
class FallbackChatClient:
    """Tries primary first, falls back to secondary on transient errors.

    Triggers fallback on: HTTPError 5xx, HTTPError 429 (rate limit),
    timeout, connection refused, generic RuntimeError raised by primary.
    Raises if BOTH providers fail.
    """

    primary: ChatClient
    secondary: ChatClient
    telemetry: Telemetry = field(default_factory=NullTelemetry)

    def complete(self, system: str, user: str, *, max_tokens: int = 2000) -> str:
        try:
            return self.primary.complete(system, user, max_tokens=max_tokens)
        except Exception as exc:
            # Sinal #1 de "cérebro doente": o primário falhou e caímos no fallback.
            self.telemetry.log_event(
                event_type="llm.fallback_triggered", component="transport",
                site="reactive", ok=0, used_fallback=1, severity="warning",
                error_type=type(exc).__name__,
            )
            print(f"[nexus brain] primary failed ({type(exc).__name__}: {exc}) — trying fallback", flush=True)
            return self.secondary.complete(system, user, max_tokens=max_tokens)


def build_chat_client_from_env(telemetry: object | None = None) -> ChatClient:
    """Choose the brain transport from env. Defaults to MiniMax-M3 with Gemini fallback.

    Cada provider é envolvido por TelemetryChatClient; o FallbackChatClient registra
    o evento de queda. Telemetria é no-op se desligada ou ausente (testes)."""
    tele = resolve_telemetry(telemetry)
    provider = os.getenv("NEXUS_BRAIN_PROVIDER", "minimax").strip().lower()

    minimax = MiniMaxChatClient(
        model=os.getenv("MINIMAX_MODEL", "MiniMax-M3"),
        base_url=os.getenv("MINIMAX_BASE_URL", "https://api.minimax.io/anthropic"),
        api_key_env="MINIMAX_API_KEY",
    )
    gemini = GeminiChatClient(
        model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash"),
        api_key_env="GEMINI_API_KEY",
    )
    minimax_t = TelemetryChatClient(inner=minimax, provider="minimax", model=minimax.model, telemetry=tele)
    gemini_t = TelemetryChatClient(inner=gemini, provider="gemini", model=gemini.model, telemetry=tele)

    if provider == "gemini":
        return gemini_t
    if provider in {"minimax", ""}:
        if os.getenv("NEXUS_BRAIN_FALLBACK", "true").strip().lower() in {"1", "true", "yes", "on"}:
            return FallbackChatClient(primary=minimax_t, secondary=gemini_t, telemetry=tele)
        return minimax_t
    return minimax_t
