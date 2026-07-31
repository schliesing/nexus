"""MiniMax Speech 2.8 HD — sintetiza texto → OGG/Opus pra voice message.

Endpoint: https://api.minimax.io/v1/t2a_v2
Modelo padrão: speech-2.8-hd
Voz padrão: Portuguese_PassionateWarrior (M jovem, intenso)

Saída: bytes OGG/Opus 48kHz mono 48kbps — formato nativo de voice
message no Telegram (sendVoice) e WhatsApp (ptt).
"""

from __future__ import annotations

import json
import os
import subprocess
import urllib.error
import urllib.request


def _env(key: str, default: str = "") -> str:
    value = os.getenv(key, default).strip()
    return value or default


# Serviço local de TTS (Kokoro + fallback edge-tts) — padrão canônico 2026-07-04,
# substitui MiniMax como voz primária pra economizar cota. Ver /root/tts-local/.
# host.docker.internal (172.28.0.1, extra_hosts do compose) alcança o host de
# dentro do container nexus-telegram-poller.
def _local_tts_enabled() -> bool:
    return _env("LOCAL_TTS_ENABLED", "true").lower() != "false"


def _fetch_local_ogg(text: str) -> bytes:
    url = _env("LOCAL_TTS_URL", "http://host.docker.internal:8791/synthesize")
    lang = _env("LOCAL_TTS_LANG", "pt-BR")
    gender = _env("LOCAL_TTS_GENDER", "m")
    timeout = int(_env("LOCAL_TTS_TIMEOUT_SECONDS", "20"))
    body = json.dumps({"text": text, "lang": lang, "gender": gender, "format": "ogg"}).encode("utf-8")
    request = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json"}, method="POST"
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        ogg = response.read()
    if not ogg or len(ogg) < 200:
        raise RuntimeError(f"TTS local retornou vazio ({len(ogg)} bytes)")
    return ogg


def is_available() -> bool:
    return bool(os.getenv("MINIMAX_API_KEY", "").strip()) and _env("NEXUS_TTS_ENABLED", "false").lower() == "true"


def _fetch_mp3(text: str) -> bytes:
    api_key = os.environ["MINIMAX_API_KEY"]
    body = {
        "model": _env("NEXUS_TTS_MODEL", "speech-2.8-hd"),
        "text": text,
        "stream": False,
        "language_boost": _env("NEXUS_TTS_LANGUAGE_BOOST", "Portuguese"),
        "output_format": "hex",
        "voice_setting": {
            "voice_id": _env("NEXUS_TTS_VOICE_ID", "Portuguese_PassionateWarrior"),
            "speed": 1.0,
            "vol": 1.0,
            "pitch": 0,
        },
        "audio_setting": {
            "sample_rate": 32000,
            "bitrate": 128000,
            "format": "mp3",
            "channel": 1,
        },
    }
    request = urllib.request.Request(
        "https://api.minimax.io/v1/t2a_v2",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
        method="POST",
    )
    timeout = int(_env("NEXUS_TTS_TIMEOUT_SECONDS", "30"))
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:200]
        raise RuntimeError(f"MiniMax TTS HTTP {exc.code}: {detail}") from exc

    audio_hex = payload.get("data", {}).get("audio")
    if not isinstance(audio_hex, str) or not audio_hex:
        raise RuntimeError(f"MiniMax TTS sem áudio: {json.dumps(payload)[:200]}")
    return bytes.fromhex(audio_hex)


def _mp3_to_ogg_opus(mp3: bytes) -> bytes:
    """Pipeia MP3 → OGG/Opus 48kHz mono 48kbps via ffmpeg em pipes."""
    proc = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner", "-loglevel", "error",
            "-i", "pipe:0",
            "-c:a", "libopus",
            "-b:a", "48k",
            "-ac", "1",
            "-ar", "48000",
            "-f", "ogg",
            "pipe:1",
        ],
        input=mp3,
        capture_output=True,
        timeout=20,
        check=True,
    )
    return proc.stdout


def synthesize_voice(text: str) -> bytes | None:
    """Texto → bytes OGG/Opus. Retorna None se TTS desabilitado ou erro."""
    text = (text or "").strip()
    if not text:
        return None
    max_chars = int(_env("NEXUS_TTS_MAX_CHARS", "800"))
    if len(text) > max_chars:
        text = text[:max_chars]

    if _local_tts_enabled():
        try:
            ogg = _fetch_local_ogg(text)
            print(f"[TTS] ✅ local | {len(text)} chars → {len(ogg)} bytes OGG", flush=True)
            return ogg
        except Exception as exc:
            print(f"[TTS] ⚠️ local falhou ({exc}) — caindo pro MiniMax", flush=True)

    if not is_available():
        return None
    try:
        mp3 = _fetch_mp3(text)
        if len(mp3) < 200:
            return None
        return _mp3_to_ogg_opus(mp3)
    except Exception as exc:
        print(f"[TTS] erro: {exc}", flush=True)
        return None
