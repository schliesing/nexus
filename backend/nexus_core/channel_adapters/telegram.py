from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from ..models import Channel, InboundMessage


class TelegramAdapter:
    webhook_path = "/webhooks/telegram"

    def parse_update(self, payload: dict[str, Any]) -> InboundMessage:
        message = payload.get("message") or payload.get("edited_message") or {}
        update_id = payload.get("update_id", "unknown")
        message_id = message.get("message_id", "unknown")
        sender = message.get("from") or {}
        chat = message.get("chat") or {}
        received_at = _from_unix_timestamp(message.get("date"))
        text = message.get("text") or message.get("caption") or ""
        audio = self._extract_audio(message)

        return InboundMessage(
            message_id=f"telegram:{update_id}:{message_id}",
            channel=Channel.TELEGRAM,
            user_id=f"telegram:{sender.get('id', 'unknown')}",
            text=text,
            audio_url=audio["audio_url"] if audio else None,
            received_at=received_at,
            metadata={
                "webhook_path": self.webhook_path,
                "provider": "telegram",
                "update_id": update_id,
                "telegram_message_id": message_id,
                "reply_chat_id": chat.get("id"),
                "chat_type": chat.get("type"),
                "sender": {
                    "id": sender.get("id"),
                    "first_name": sender.get("first_name"),
                    "username": sender.get("username"),
                },
                **({"audio": audio} if audio else {}),
            },
        )

    def _extract_audio(self, message: dict[str, Any]) -> dict[str, Any] | None:
        voice = message.get("voice")
        if voice:
            file_id = voice.get("file_id")
            return {
                "kind": "voice",
                "file_id": file_id,
                "file_unique_id": voice.get("file_unique_id"),
                "duration_seconds": voice.get("duration"),
                "mime_type": voice.get("mime_type"),
                "file_size": voice.get("file_size"),
                "audio_url": f"telegram://file/{file_id}",
            }

        audio = message.get("audio")
        if audio:
            file_id = audio.get("file_id")
            return {
                "kind": "audio",
                "file_id": file_id,
                "file_unique_id": audio.get("file_unique_id"),
                "duration_seconds": audio.get("duration"),
                "mime_type": audio.get("mime_type"),
                "file_size": audio.get("file_size"),
                "file_name": audio.get("file_name"),
                "audio_url": f"telegram://file/{file_id}",
            }
        return None


def _from_unix_timestamp(value: int | str | None) -> datetime:
    if value is None:
        return datetime.now(timezone.utc)
    return datetime.fromtimestamp(int(value), tz=timezone.utc)

