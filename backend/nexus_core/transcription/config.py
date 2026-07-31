from __future__ import annotations

import os
from collections.abc import Mapping

from .providers import (
    FasterWhisperPythonProvider,
    LocalWhisperCommandProvider,
    LocalWhisperPythonProvider,
    MissingTranscriptionProvider,
)
from .service import VoiceTranscriptionService


SUPPORTED_STT_PROVIDERS = {
    "",
    "missing",
    "none",
    "local-whisper-command",
    "local-whisper-python",
    "local-faster-whisper",
}


def build_transcription_service_from_env(values: Mapping[str, str] | None = None) -> VoiceTranscriptionService:
    env = values if values is not None else os.environ
    provider = _value(env, "STT_PROVIDER", "missing").lower()
    language_hint = _value(env, "STT_LANGUAGE_HINT", "pt-BR")

    if provider not in SUPPORTED_STT_PROVIDERS:
        raise ValueError(
            f"Unsupported STT_PROVIDER={provider!r}. "
            f"Supported providers: {', '.join(sorted(SUPPORTED_STT_PROVIDERS - {''}))}."
        )

    if provider in {"", "missing", "none"}:
        return VoiceTranscriptionService(
            provider=MissingTranscriptionProvider(),
            language_hint=language_hint,
        )

    if provider == "local-faster-whisper":
        return VoiceTranscriptionService(
            provider=FasterWhisperPythonProvider(
                model=_value(env, "LOCAL_WHISPER_MODEL", "large-v3-turbo"),
                language=_value(env, "LOCAL_WHISPER_LANGUAGE", "pt"),
                model_dir=_optional_value(env, "LOCAL_WHISPER_MODEL_DIR"),
                device=_value(env, "LOCAL_WHISPER_DEVICE", "cpu"),
                compute_type=_value(env, "LOCAL_WHISPER_COMPUTE_TYPE", "int8"),
                cpu_threads=_int_value(env, "LOCAL_WHISPER_CPU_THREADS", default=0),
                num_workers=_int_value(env, "LOCAL_WHISPER_NUM_WORKERS", default=1),
                idle_timeout_seconds=_int_value(env, "LOCAL_WHISPER_IDLE_TIMEOUT_SECONDS", default=300),
                beam_size=_int_value(env, "LOCAL_WHISPER_BEAM_SIZE", default=5),
                vad_enabled=_bool_value(env, "VAD_ENABLED", default=False),
                vad_threshold=_float_value(env, "SILERO_VAD_THRESHOLD", default=0.5),
                vad_min_speech_seconds=_float_value(env, "SILERO_VAD_MIN_SPEECH_SECONDS", default=0.25),
                vad_min_silence_ms=_int_value(env, "SILERO_VAD_MIN_SILENCE_MS", default=120),
                vad_speech_pad_ms=_int_value(env, "SILERO_VAD_SPEECH_PAD_MS", default=180),
                vad_sampling_rate=_int_value(env, "SILERO_VAD_SAMPLING_RATE", default=16000),
            ),
            language_hint=language_hint,
        )

    if provider == "local-whisper-python":
        return VoiceTranscriptionService(
            provider=LocalWhisperPythonProvider(
                model=_value(env, "LOCAL_WHISPER_MODEL", "large-v3-turbo"),
                language=_value(env, "LOCAL_WHISPER_LANGUAGE", "pt"),
                model_dir=_optional_value(env, "LOCAL_WHISPER_MODEL_DIR"),
                device=_value(env, "LOCAL_WHISPER_DEVICE", "cpu"),
                preload=_bool_value(env, "LOCAL_WHISPER_PRELOAD", default=False),
                torch_threads=_optional_int(env, "LOCAL_WHISPER_TORCH_THREADS"),
                vad_enabled=_bool_value(env, "VAD_ENABLED", default=False),
                vad_threshold=_float_value(env, "SILERO_VAD_THRESHOLD", default=0.5),
                vad_min_speech_seconds=_float_value(env, "SILERO_VAD_MIN_SPEECH_SECONDS", default=0.25),
                vad_min_silence_ms=_int_value(env, "SILERO_VAD_MIN_SILENCE_MS", default=120),
                vad_speech_pad_ms=_int_value(env, "SILERO_VAD_SPEECH_PAD_MS", default=180),
                vad_sampling_rate=_int_value(env, "SILERO_VAD_SAMPLING_RATE", default=16000),
            ),
            language_hint=language_hint,
        )

    return VoiceTranscriptionService(
        provider=LocalWhisperCommandProvider(
            command=_value(env, "LOCAL_WHISPER_COMMAND", "whisper"),
            model=_value(env, "LOCAL_WHISPER_MODEL", "large-v3-turbo"),
            language=_value(env, "LOCAL_WHISPER_LANGUAGE", "pt"),
            model_dir=_optional_value(env, "LOCAL_WHISPER_MODEL_DIR"),
        ),
        language_hint=language_hint,
    )


def _value(env: Mapping[str, str], key: str, default: str) -> str:
    value = env.get(key, default)
    return value.strip() if value.strip() else default


def _optional_value(env: Mapping[str, str], key: str) -> str | None:
    value = env.get(key, "").strip()
    return value or None


def _bool_value(env: Mapping[str, str], key: str, *, default: bool) -> bool:
    value = env.get(key, "").strip().lower()
    if not value:
        return default
    return value in {"1", "true", "yes", "on"}


def _optional_int(env: Mapping[str, str], key: str) -> int | None:
    value = env.get(key, "").strip()
    if not value:
        return None
    return int(value)


def _int_value(env: Mapping[str, str], key: str, *, default: int) -> int:
    value = env.get(key, "").strip()
    if not value:
        return default
    return int(value)


def _float_value(env: Mapping[str, str], key: str, *, default: float) -> float:
    value = env.get(key, "").strip()
    if not value:
        return default
    return float(value)
