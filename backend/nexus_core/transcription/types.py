from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from ..models import InboundMessage


@dataclass(frozen=True)
class TranscriptionRequest:
    audio_url: str
    message: InboundMessage
    language_hint: str = "pt-BR"
    context_hints: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Segment:
    start_seconds: float
    end_seconds: float
    text: str
    confidence: float | None = None


@dataclass(frozen=True)
class TranscriptionResult:
    text: str
    language: str
    confidence: float
    provider: str
    model: str
    duration_seconds: float | None = None
    segments: list[Segment] = field(default_factory=list)
    context_hints: list[str] = field(default_factory=list)
    metadata: dict[str, object] = field(default_factory=dict)


class TranscriptionProvider(Protocol):
    def transcribe(self, request: TranscriptionRequest) -> TranscriptionResult:
        raise NotImplementedError
