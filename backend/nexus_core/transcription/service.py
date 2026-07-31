from __future__ import annotations

from dataclasses import dataclass, field

from ..models import InboundMessage
from .providers import MissingTranscriptionProvider
from .types import TranscriptionProvider, TranscriptionRequest, TranscriptionResult


@dataclass
class VoiceTranscriptionService:
    provider: TranscriptionProvider = field(default_factory=MissingTranscriptionProvider)
    language_hint: str = "pt-BR"

    def should_transcribe(self, message: InboundMessage) -> bool:
        return bool(message.audio_url and not message.text.strip())

    def transcribe_message(self, message: InboundMessage) -> TranscriptionResult | None:
        if not self.should_transcribe(message):
            return None
        request = TranscriptionRequest(
            audio_url=message.audio_url or "",
            message=message,
            language_hint=self.language_hint,
            context_hints=[
                message.channel.value,
                "voice_note",
                self.language_hint,
                "personal_assistant",
            ],
        )
        return self.provider.transcribe(request)

    def message_with_transcript(self, message: InboundMessage, result: TranscriptionResult) -> InboundMessage:
        metadata = dict(message.metadata)
        metadata["transcription"] = {
            "provider": result.provider,
            "model": result.model,
            "language": result.language,
            "confidence": result.confidence,
            "duration_seconds": result.duration_seconds,
            "segments_count": len(result.segments),
            "metadata": result.metadata,
        }
        return InboundMessage(
            message_id=message.message_id,
            channel=message.channel,
            user_id=message.user_id,
            text=result.text,
            audio_url=message.audio_url,
            received_at=message.received_at,
            metadata=metadata,
        )
