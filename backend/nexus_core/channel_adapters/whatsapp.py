from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from ..models import Channel, InboundMessage


class WhatsAppAdapter:
    baileys_webhook_path = "/webhooks/baileys/whatsapp"
    cloud_webhook_path = "/webhooks/whatsapp"

    def parse_webhook(self, payload: dict[str, Any]) -> list[InboundMessage]:
        if payload.get("source") == "baileys" or payload.get("event") == "messages.upsert":
            return self._parse_baileys_webhook(payload)

        inbound: list[InboundMessage] = []
        for entry in payload.get("entry", []):
            for change in entry.get("changes", []):
                value = change.get("value") or {}
                metadata = value.get("metadata") or {}
                for message in value.get("messages", []):
                    inbound.append(self._parse_message(message, metadata))
        return inbound

    def _parse_baileys_webhook(self, payload: dict[str, Any]) -> list[InboundMessage]:
        inbound: list[InboundMessage] = []
        for raw_message in payload.get("messages", []):
            key = raw_message.get("key") or {}
            if key.get("fromMe"):
                continue
            message_id = key.get("id", "unknown")
            remote_jid = key.get("remoteJid", "unknown")
            body = raw_message.get("message") or {}
            text = self._extract_baileys_text(body)
            audio = self._extract_baileys_audio(raw_message, body)
            inbound.append(
                InboundMessage(
                    message_id=f"baileys:{message_id}",
                    channel=Channel.WHATSAPP,
                    user_id=f"whatsapp:{_phone_from_jid(remote_jid)}",
                    text=text,
                    audio_url=audio["audio_url"] if audio else None,
                    received_at=_from_unix_timestamp(raw_message.get("messageTimestamp")),
                    metadata={
                        "webhook_path": self.baileys_webhook_path,
                        "provider": "whatsapp",
                        "transport": "baileys",
                        "event": payload.get("event"),
                        "remote_jid": remote_jid,
                        "push_name": raw_message.get("pushName"),
                        "message_type": _baileys_message_type(body),
                        "baileys_message_id": message_id,
                        **({"audio": audio} if audio else {}),
                    },
                )
            )
        return inbound

    def _parse_message(self, message: dict[str, Any], metadata: dict[str, Any]) -> InboundMessage:
        message_type = message.get("type", "unknown")
        text = ""
        audio = None
        if message_type == "text":
            text = (message.get("text") or {}).get("body", "")
        elif message_type in {"audio", "voice"}:
            audio = self._extract_audio(message, message_type)

        return InboundMessage(
            message_id=f"whatsapp:{message.get('id', 'unknown')}",
            channel=Channel.WHATSAPP,
            user_id=f"whatsapp:{message.get('from', 'unknown')}",
            text=text,
            audio_url=audio["audio_url"] if audio else None,
            received_at=_from_unix_timestamp(message.get("timestamp")),
            metadata={
                "webhook_path": self.cloud_webhook_path,
                "provider": "whatsapp",
                "transport": "cloud_api",
                "message_type": message_type,
                "phone_number_id": metadata.get("phone_number_id"),
                "whatsapp_message_id": message.get("id"),
                **({"audio": audio} if audio else {}),
            },
        )

    def _extract_audio(self, message: dict[str, Any], message_type: str) -> dict[str, Any]:
        audio_payload = message.get(message_type) or message.get("audio") or {}
        media_id = audio_payload.get("id")
        return {
            "kind": message_type,
            "media_id": media_id,
            "mime_type": audio_payload.get("mime_type"),
            "sha256": audio_payload.get("sha256"),
            "audio_url": f"whatsapp://media/{media_id}",
        }

    def _extract_baileys_text(self, body: dict[str, Any]) -> str:
        if body.get("conversation"):
            return str(body["conversation"])
        if body.get("extendedTextMessage"):
            return str((body.get("extendedTextMessage") or {}).get("text", ""))
        if body.get("imageMessage"):
            return str((body.get("imageMessage") or {}).get("caption", ""))
        if body.get("videoMessage"):
            return str((body.get("videoMessage") or {}).get("caption", ""))
        return ""

    def _extract_baileys_audio(self, raw_message: dict[str, Any], body: dict[str, Any]) -> dict[str, Any] | None:
        audio_payload = body.get("audioMessage") or body.get("pttMessage")
        if not audio_payload:
            return None
        media = raw_message.get("media") or {}
        message_id = (raw_message.get("key") or {}).get("id", "unknown")
        audio_url = media.get("local_path") or media.get("url") or f"baileys://message/{message_id}/audio"
        return {
            "kind": "audioMessage",
            "message_id": message_id,
            "mime_type": audio_payload.get("mimetype"),
            "duration_seconds": audio_payload.get("seconds"),
            "sha256": media.get("sha256"),
            "audio_url": audio_url,
        }


def verify_whatsapp_webhook(
    mode: str | None,
    token: str | None,
    challenge: str | None,
    expected_verify_token: str,
) -> str | None:
    if mode == "subscribe" and token == expected_verify_token:
        return challenge
    return None


def _from_unix_timestamp(value: int | str | None) -> datetime:
    if value is None:
        return datetime.now(timezone.utc)
    return datetime.fromtimestamp(int(value), tz=timezone.utc)


def _phone_from_jid(jid: str) -> str:
    return jid.split("@", 1)[0]


def _baileys_message_type(body: dict[str, Any]) -> str:
    for key in (
        "conversation",
        "extendedTextMessage",
        "audioMessage",
        "pttMessage",
        "imageMessage",
        "videoMessage",
    ):
        if key in body:
            return key
    return "unknown"
