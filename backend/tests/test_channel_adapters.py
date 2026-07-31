import unittest
from datetime import datetime, timezone

from nexus_core.channel_adapters.telegram import TelegramAdapter
from nexus_core.channel_adapters.whatsapp import WhatsAppAdapter, verify_whatsapp_webhook


class TelegramAdapterTests(unittest.TestCase):
    def test_parses_text_update_into_inbound_message(self):
        payload = {
            "update_id": 1001,
            "message": {
                "message_id": 77,
                "date": 1781788800,
                "chat": {"id": 12345, "type": "private"},
                "from": {"id": 67890, "first_name": "Rafael"},
                "text": "Preciso revisar proposta do Nexus com Ana ate 2026-06-21",
            },
        }

        message = TelegramAdapter().parse_update(payload)

        self.assertEqual(message.message_id, "telegram:1001:77")
        self.assertEqual(message.user_id, "telegram:67890")
        self.assertEqual(message.text, "Preciso revisar proposta do Nexus com Ana ate 2026-06-21")
        self.assertIsNone(message.audio_url)
        self.assertEqual(message.metadata["webhook_path"], "/webhooks/telegram")
        self.assertEqual(message.metadata["reply_chat_id"], 12345)

    def test_parses_voice_update_into_audio_message(self):
        payload = {
            "update_id": 1002,
            "message": {
                "message_id": 78,
                "date": 1781788860,
                "chat": {"id": 12345, "type": "private"},
                "from": {"id": 67890, "first_name": "Rafael"},
                "voice": {
                    "file_id": "AwACAgEAAxkBAAI",
                    "file_unique_id": "voice-unique",
                    "duration": 12,
                    "mime_type": "audio/ogg",
                    "file_size": 32100,
                },
            },
        }

        message = TelegramAdapter().parse_update(payload)

        self.assertEqual(message.message_id, "telegram:1002:78")
        self.assertEqual(message.user_id, "telegram:67890")
        self.assertEqual(message.text, "")
        self.assertEqual(message.audio_url, "telegram://file/AwACAgEAAxkBAAI")
        self.assertEqual(message.metadata["audio"]["file_id"], "AwACAgEAAxkBAAI")
        self.assertEqual(message.metadata["audio"]["duration_seconds"], 12)


class WhatsAppAdapterTests(unittest.TestCase):
    def test_parses_baileys_text_upsert_into_inbound_message(self):
        payload = {
            "source": "baileys",
            "event": "messages.upsert",
            "messages": [
                {
                    "key": {
                        "id": "BAE512345",
                        "remoteJid": "5511999998888@s.whatsapp.net",
                        "fromMe": False,
                    },
                    "messageTimestamp": 1781788800,
                    "pushName": "Rafael",
                    "message": {
                        "conversation": "Ideia: conectar rotina, agenda e notas no Nexus"
                    },
                }
            ],
        }

        messages = WhatsAppAdapter().parse_webhook(payload)

        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0].message_id, "baileys:BAE512345")
        self.assertEqual(messages[0].user_id, "whatsapp:5511999998888")
        self.assertEqual(messages[0].text, "Ideia: conectar rotina, agenda e notas no Nexus")
        self.assertEqual(messages[0].metadata["transport"], "baileys")
        self.assertEqual(messages[0].metadata["webhook_path"], "/webhooks/baileys/whatsapp")

    def test_parses_baileys_audio_upsert_into_audio_message(self):
        payload = {
            "source": "baileys",
            "event": "messages.upsert",
            "messages": [
                {
                    "key": {
                        "id": "BAE5AUDIO",
                        "remoteJid": "5511999998888@s.whatsapp.net",
                        "fromMe": False,
                    },
                    "messageTimestamp": 1781788860,
                    "message": {
                        "audioMessage": {
                            "mimetype": "audio/ogg; codecs=opus",
                            "seconds": 18,
                        }
                    },
                    "media": {
                        "local_path": "/tmp/nexus/baileys/BAE5AUDIO.ogg",
                        "sha256": "abc123",
                    },
                }
            ],
        }

        messages = WhatsAppAdapter().parse_webhook(payload)

        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0].message_id, "baileys:BAE5AUDIO")
        self.assertEqual(messages[0].audio_url, "/tmp/nexus/baileys/BAE5AUDIO.ogg")
        self.assertEqual(messages[0].metadata["audio"]["kind"], "audioMessage")
        self.assertEqual(messages[0].metadata["audio"]["duration_seconds"], 18)

    def test_verifies_whatsapp_webhook_challenge(self):
        challenge = verify_whatsapp_webhook(
            mode="subscribe",
            token="dev-verify-token",
            challenge="123456",
            expected_verify_token="dev-verify-token",
        )

        self.assertEqual(challenge, "123456")

    def test_parses_text_webhook_into_inbound_message(self):
        payload = {
            "entry": [
                {
                    "changes": [
                        {
                            "value": {
                                "metadata": {"phone_number_id": "999"},
                                "messages": [
                                    {
                                        "from": "5511999998888",
                                        "id": "wamid.HBgM",
                                        "timestamp": "1781788800",
                                        "type": "text",
                                        "text": {"body": "Ideia: conectar agenda e memoria no Nexus"},
                                    }
                                ],
                            }
                        }
                    ]
                }
            ]
        }

        messages = WhatsAppAdapter().parse_webhook(payload)

        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0].message_id, "whatsapp:wamid.HBgM")
        self.assertEqual(messages[0].user_id, "whatsapp:5511999998888")
        self.assertEqual(messages[0].text, "Ideia: conectar agenda e memoria no Nexus")
        self.assertIsNone(messages[0].audio_url)
        self.assertEqual(messages[0].metadata["webhook_path"], "/webhooks/whatsapp")

    def test_parses_audio_webhook_into_audio_message(self):
        payload = {
            "entry": [
                {
                    "changes": [
                        {
                            "value": {
                                "metadata": {"phone_number_id": "999"},
                                "messages": [
                                    {
                                        "from": "5511999998888",
                                        "id": "wamid.audio",
                                        "timestamp": "1781788860",
                                        "type": "audio",
                                        "audio": {
                                            "id": "media-id-123",
                                            "mime_type": "audio/ogg",
                                            "sha256": "abc123",
                                        },
                                    }
                                ],
                            }
                        }
                    ]
                }
            ]
        }

        messages = WhatsAppAdapter().parse_webhook(payload)

        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0].message_id, "whatsapp:wamid.audio")
        self.assertEqual(messages[0].audio_url, "whatsapp://media/media-id-123")
        self.assertEqual(messages[0].metadata["audio"]["media_id"], "media-id-123")
        self.assertEqual(messages[0].received_at, datetime(2026, 6, 18, 13, 21, tzinfo=timezone.utc))


if __name__ == "__main__":
    unittest.main()
