from __future__ import annotations

import json
import math
import os
import subprocess
import tempfile
import threading
import time
import wave
from dataclasses import dataclass
from pathlib import Path

from .types import Segment, TranscriptionProvider, TranscriptionRequest, TranscriptionResult

_WHISPER_MODEL_CACHE: dict[tuple[str, str | None, str], object] = {}
_SILERO_VAD_CACHE: dict[str, object] = {}

# faster-whisper state: keeps model + last_used timestamp per cache_key
# so a background thread can evict idle models and free RAM.
_FASTER_WHISPER_STATE: dict[tuple, dict] = {}
_FASTER_WHISPER_LOCK = threading.Lock()
_FASTER_WHISPER_REAPER_STARTED = False


@dataclass(frozen=True)
class MissingTranscriptionProvider:
    provider_name: str = "missing-stt-provider"

    def transcribe(self, request: TranscriptionRequest) -> TranscriptionResult:
        raise RuntimeError(
            "No STT provider configured. Configure a Whisper/faster-whisper/whisper.cpp provider "
            "or inject a TranscriptionProvider."
        )


@dataclass(frozen=True)
class LocalWhisperCommandProvider:
    command: str = "whisper"
    model: str = "large-v3-turbo"
    language: str = "pt"
    model_dir: str | None = None

    def transcribe(self, request: TranscriptionRequest) -> TranscriptionResult:
        with tempfile.TemporaryDirectory(prefix="nexus-whisper-") as output_dir:
            command = [
                self.command,
                request.audio_url,
                "--model",
                self.model,
                "--language",
                self.language,
                "--output_format",
                "json",
                "--output_dir",
                output_dir,
                "--verbose",
                "False",
                "--fp16",
                "False",
            ]
            if self.model_dir:
                command.extend(["--model_dir", self.model_dir])
            completed = subprocess.run(
                command,
                check=True,
                capture_output=True,
                text=True,
            )
            payload = _load_whisper_json(request.audio_url, output_dir, completed.stdout)
        text = payload.get("text", "").strip()
        segments = [
            Segment(
                start_seconds=float(segment.get("start", 0.0)),
                end_seconds=float(segment.get("end", 0.0)),
                text=str(segment.get("text", "")).strip(),
                confidence=None,
            )
            for segment in payload.get("segments", [])
        ]
        return TranscriptionResult(
            text=text,
            language="pt-BR",
            confidence=0.8,
            provider="local-whisper-command",
            model=self.model,
            duration_seconds=segments[-1].end_seconds if segments else None,
            segments=segments,
            context_hints=request.context_hints,
        )


@dataclass(frozen=True)
class LocalWhisperPythonProvider:
    model: str = "large-v3-turbo"
    language: str = "pt"
    model_dir: str | None = None
    device: str = "cpu"
    preload: bool = False
    torch_threads: int | None = None
    vad_enabled: bool = False
    vad_threshold: float = 0.5
    vad_min_speech_seconds: float = 0.25
    vad_min_silence_ms: int = 120
    vad_speech_pad_ms: int = 180
    vad_sampling_rate: int = 16000

    def __post_init__(self) -> None:
        if self.preload:
            self._load_model()
        if self.preload and self.vad_enabled:
            self._load_vad_model()

    def transcribe(self, request: TranscriptionRequest) -> TranscriptionResult:
        audio_path = request.audio_url
        temporary_audio_path: str | None = None
        vad_metadata: dict[str, object] = {}
        if self.vad_enabled:
            filtered = self._filter_speech(request.audio_url)
            vad_metadata = filtered["metadata"]
            temporary_audio_path = filtered["audio_path"]
            if temporary_audio_path is None:
                return TranscriptionResult(
                    text="",
                    language="pt-BR",
                    confidence=0.0,
                    provider="local-whisper-python+silero-vad",
                    model=self.model,
                    duration_seconds=0.0,
                    segments=[],
                    context_hints=request.context_hints,
                    metadata=vad_metadata,
                )
            audio_path = temporary_audio_path

        model = self._load_model()
        try:
            payload = model.transcribe(
                audio_path,
                language=self.language,
                fp16=False,
                verbose=False,
            )
        finally:
            if temporary_audio_path:
                _safe_unlink(temporary_audio_path)
        segments = [
            Segment(
                start_seconds=float(segment.get("start", 0.0)),
                end_seconds=float(segment.get("end", 0.0)),
                text=str(segment.get("text", "")).strip(),
                confidence=None,
            )
            for segment in payload.get("segments", [])
        ]
        return TranscriptionResult(
            text=str(payload.get("text", "")).strip(),
            language="pt-BR",
            confidence=0.8,
            provider="local-whisper-python",
            model=self.model,
            duration_seconds=segments[-1].end_seconds if segments else None,
            segments=segments,
            context_hints=request.context_hints,
            metadata=vad_metadata,
        )

    def _load_model(self) -> object:
        if self.torch_threads is not None:
            try:
                import torch

                torch.set_num_threads(self.torch_threads)
            except Exception:
                pass
        cache_key = (self.model, self.model_dir, self.device)
        if cache_key not in _WHISPER_MODEL_CACHE:
            import whisper

            print(
                f"Loading Whisper model {self.model} on {self.device} for reusable transcription",
                flush=True,
            )
            _WHISPER_MODEL_CACHE[cache_key] = whisper.load_model(
                self.model,
                device=self.device,
                download_root=self.model_dir,
            )
            print(f"Whisper model {self.model} ready", flush=True)
        return _WHISPER_MODEL_CACHE[cache_key]

    def _load_vad_model(self) -> object:
        cache_key = "silero-vad"
        if cache_key not in _SILERO_VAD_CACHE:
            from silero_vad import load_silero_vad

            print("Loading Silero VAD for speech pre-filtering", flush=True)
            _SILERO_VAD_CACHE[cache_key] = load_silero_vad()
            print("Silero VAD ready", flush=True)
        return _SILERO_VAD_CACHE[cache_key]

    def _filter_speech(self, audio_path: str) -> dict[str, object]:
        from silero_vad import get_speech_timestamps
        import torch

        model = self._load_vad_model()
        wav_path = _convert_to_mono_wav(audio_path, self.vad_sampling_rate)
        keep_wav_path = False
        try:
            wav = _read_wav_tensor(wav_path)
            total_samples = int(wav.shape[-1])
            total_seconds = total_samples / self.vad_sampling_rate if self.vad_sampling_rate else None
            speech_timestamps = get_speech_timestamps(
                wav,
                model,
                sampling_rate=self.vad_sampling_rate,
                threshold=self.vad_threshold,
                min_silence_duration_ms=self.vad_min_silence_ms,
                speech_pad_ms=self.vad_speech_pad_ms,
                return_seconds=False,
            )
            speech_samples = sum(int(item["end"]) - int(item["start"]) for item in speech_timestamps)
            speech_seconds = speech_samples / self.vad_sampling_rate if self.vad_sampling_rate else 0.0
            metadata: dict[str, object] = {
                "vad_provider": "silero-vad",
                "vad_enabled": True,
                "vad_threshold": self.vad_threshold,
                "vad_total_seconds": total_seconds,
                "vad_speech_seconds": speech_seconds,
                "vad_speech_segments": len(speech_timestamps),
                "vad_sampling_rate": self.vad_sampling_rate,
            }
            if speech_seconds < self.vad_min_speech_seconds:
                metadata["vad_below_min_speech"] = True
                if speech_timestamps:
                    metadata["vad_fallback_to_full_audio"] = True
                    metadata["vad_output_seconds"] = total_seconds
                    keep_wav_path = True
                    return {"audio_path": wav_path, "metadata": metadata}
                metadata["vad_skipped_whisper"] = True
                metadata["vad_skip_reason"] = "no_speech_detected"
                return {"audio_path": None, "metadata": metadata}

            chunks = [wav[int(item["start"]) : int(item["end"])] for item in speech_timestamps]
            speech_only = torch.cat(chunks) if chunks else wav
            output_path = _write_wav_tensor(speech_only, self.vad_sampling_rate)
            metadata["vad_output_seconds"] = float(speech_only.shape[-1]) / self.vad_sampling_rate
            return {"audio_path": output_path, "metadata": metadata}
        finally:
            if not keep_wav_path:
                _safe_unlink(wav_path)


@dataclass(frozen=True)
class FasterWhisperPythonProvider:
    """faster-whisper provider with int8 quantization and lazy load.

    Uses ~30% less RAM than openai-whisper and runs 4x faster. After
    `idle_timeout_seconds` without transcription requests, the model is
    evicted from memory by a background reaper thread.
    """

    model: str = "large-v3-turbo"
    language: str = "pt"
    model_dir: str | None = None
    device: str = "cpu"
    compute_type: str = "int8"
    cpu_threads: int = 0
    num_workers: int = 1
    idle_timeout_seconds: int = 300
    beam_size: int = 5
    vad_enabled: bool = False
    vad_threshold: float = 0.5
    vad_min_speech_seconds: float = 0.25
    vad_min_silence_ms: int = 120
    vad_speech_pad_ms: int = 180
    vad_sampling_rate: int = 16000

    def transcribe(self, request: TranscriptionRequest) -> TranscriptionResult:
        audio_path = request.audio_url
        temporary_audio_path: str | None = None
        vad_metadata: dict[str, object] = {}
        if self.vad_enabled:
            filtered = self._filter_speech(request.audio_url)
            vad_metadata = filtered["metadata"]
            temporary_audio_path = filtered["audio_path"]
            if temporary_audio_path is None:
                return TranscriptionResult(
                    text="",
                    language="pt-BR",
                    confidence=0.0,
                    provider="local-faster-whisper+silero-vad",
                    model=self.model,
                    duration_seconds=0.0,
                    segments=[],
                    context_hints=request.context_hints,
                    metadata=vad_metadata,
                )
            audio_path = temporary_audio_path

        model = self._load_model()
        avg_logprobs: list[float] = []
        no_speech_probs: list[float] = []
        try:
            segments_iter, info = model.transcribe(
                audio_path,
                language=self.language,
                beam_size=self.beam_size,
            )
            segments: list[Segment] = []
            text_parts: list[str] = []
            for s in segments_iter:
                seg_logprob = getattr(s, "avg_logprob", None)
                seg_no_speech = getattr(s, "no_speech_prob", None)
                if seg_logprob is not None:
                    avg_logprobs.append(float(seg_logprob))
                if seg_no_speech is not None:
                    no_speech_probs.append(float(seg_no_speech))
                segments.append(
                    Segment(
                        start_seconds=float(s.start),
                        end_seconds=float(s.end),
                        text=s.text.strip(),
                        confidence=_logprob_to_confidence(seg_logprob),
                    )
                )
                text_parts.append(s.text)
        finally:
            if temporary_audio_path:
                _safe_unlink(temporary_audio_path)

        # touch last_used after a successful transcription
        self._touch_last_used()

        # Qualidade REAL (não mais confidence=0.8 hardcoded). avg_logprob é
        # tipicamente negativo: ~-0.2 ótimo, < -1.0 ruim. no_speech_prob alto =
        # provavelmente não há fala. Esses números deixam o pipeline responder
        # honesto "não entendi o áudio" em vez de mandar lixo pro cérebro.
        text = "".join(text_parts).strip()
        mean_logprob = sum(avg_logprobs) / len(avg_logprobs) if avg_logprobs else None
        max_no_speech = max(no_speech_probs) if no_speech_probs else None
        confidence = _logprob_to_confidence(mean_logprob)
        low_quality = _is_low_quality(text, mean_logprob, max_no_speech)
        quality_metadata = dict(vad_metadata)
        quality_metadata.update(
            {
                "stt_mean_avg_logprob": mean_logprob,
                "stt_max_no_speech_prob": max_no_speech,
                "stt_low_quality": low_quality,
                "stt_segments": len(segments),
                "stt_chars": len(text),
            }
        )

        return TranscriptionResult(
            text=text,
            language="pt-BR",
            confidence=confidence if confidence is not None else 0.0,
            provider="local-faster-whisper",
            model=self.model,
            duration_seconds=segments[-1].end_seconds if segments else float(info.duration),
            segments=segments,
            context_hints=request.context_hints,
            metadata=quality_metadata,
        )

    def _cache_key(self) -> tuple:
        return ("faster-whisper", self.model, self.model_dir, self.device, self.compute_type)

    def _load_model(self) -> object:
        global _FASTER_WHISPER_REAPER_STARTED
        self._configure_huggingface_cache_env()
        key = self._cache_key()
        with _FASTER_WHISPER_LOCK:
            entry = _FASTER_WHISPER_STATE.get(key)
            if entry is None or entry.get("model") is None:
                from faster_whisper import WhisperModel

                print(
                    f"Loading faster-whisper {self.model} on {self.device} ({self.compute_type})",
                    flush=True,
                )
                model = WhisperModel(
                    self.model,
                    device=self.device,
                    compute_type=self.compute_type,
                    download_root=self.model_dir,
                    cpu_threads=self.cpu_threads,
                    num_workers=self.num_workers,
                )
                _FASTER_WHISPER_STATE[key] = {
                    "model": model,
                    "last_used": time.time(),
                    "idle_timeout": self.idle_timeout_seconds,
                }
                print(f"faster-whisper {self.model} ready", flush=True)
            else:
                entry["last_used"] = time.time()

            if not _FASTER_WHISPER_REAPER_STARTED and self.idle_timeout_seconds > 0:
                _FASTER_WHISPER_REAPER_STARTED = True
                t = threading.Thread(target=_faster_whisper_reaper, daemon=True)
                t.start()

            return _FASTER_WHISPER_STATE[key]["model"]

    def _configure_huggingface_cache_env(self) -> None:
        if not self.model_dir:
            return
        # HF_HOME e HF_HUB_CACHE precisam apontar para a MESMA raiz que o
        # download_root passado ao WhisperModel; convenções desalinhadas
        # provocam faster-whisper baixar fora do volume mount, re-downloads
        # silenciosos após restart, e modelos órfãos consumindo disco.
        cache_root = Path(self.model_dir)
        os.environ.setdefault("HOME", "/home/nexus")
        os.environ.setdefault("XDG_CACHE_HOME", str(cache_root.parent))
        os.environ.setdefault("HF_HOME", str(cache_root))
        os.environ.setdefault("HF_HUB_CACHE", str(cache_root))
        os.environ.setdefault("HF_XET_CACHE", str(cache_root / "xet"))
        os.environ.setdefault("HF_HUB_DISABLE_XET", "1")

    def _touch_last_used(self) -> None:
        key = self._cache_key()
        with _FASTER_WHISPER_LOCK:
            entry = _FASTER_WHISPER_STATE.get(key)
            if entry is not None:
                entry["last_used"] = time.time()

    def _load_vad_model(self) -> object:
        cache_key = "silero-vad"
        if cache_key not in _SILERO_VAD_CACHE:
            from silero_vad import load_silero_vad

            print("Loading Silero VAD for speech pre-filtering", flush=True)
            _SILERO_VAD_CACHE[cache_key] = load_silero_vad()
            print("Silero VAD ready", flush=True)
        return _SILERO_VAD_CACHE[cache_key]

    def _filter_speech(self, audio_path: str) -> dict[str, object]:
        # mirrors LocalWhisperPythonProvider._filter_speech
        from silero_vad import get_speech_timestamps
        import torch

        model = self._load_vad_model()
        wav_path = _convert_to_mono_wav(audio_path, self.vad_sampling_rate)
        keep_wav_path = False
        try:
            wav = _read_wav_tensor(wav_path)
            total_samples = int(wav.shape[-1])
            total_seconds = total_samples / self.vad_sampling_rate if self.vad_sampling_rate else None
            speech_timestamps = get_speech_timestamps(
                wav,
                model,
                sampling_rate=self.vad_sampling_rate,
                threshold=self.vad_threshold,
                min_silence_duration_ms=self.vad_min_silence_ms,
                speech_pad_ms=self.vad_speech_pad_ms,
                return_seconds=False,
            )
            speech_samples = sum(int(item["end"]) - int(item["start"]) for item in speech_timestamps)
            speech_seconds = speech_samples / self.vad_sampling_rate if self.vad_sampling_rate else 0.0
            metadata: dict[str, object] = {
                "vad_provider": "silero-vad",
                "vad_enabled": True,
                "vad_threshold": self.vad_threshold,
                "vad_total_seconds": total_seconds,
                "vad_speech_seconds": speech_seconds,
                "vad_speech_segments": len(speech_timestamps),
                "vad_sampling_rate": self.vad_sampling_rate,
            }
            if speech_seconds < self.vad_min_speech_seconds:
                metadata["vad_below_min_speech"] = True
                if speech_timestamps:
                    metadata["vad_fallback_to_full_audio"] = True
                    metadata["vad_output_seconds"] = total_seconds
                    keep_wav_path = True
                    return {"audio_path": wav_path, "metadata": metadata}
                metadata["vad_skipped_whisper"] = True
                metadata["vad_skip_reason"] = "no_speech_detected"
                return {"audio_path": None, "metadata": metadata}

            chunks = [wav[int(item["start"]) : int(item["end"])] for item in speech_timestamps]
            speech_only = torch.cat(chunks) if chunks else wav
            output_path = _write_wav_tensor(speech_only, self.vad_sampling_rate)
            metadata["vad_output_seconds"] = float(speech_only.shape[-1]) / self.vad_sampling_rate
            return {"audio_path": output_path, "metadata": metadata}
        finally:
            if not keep_wav_path:
                _safe_unlink(wav_path)


def _faster_whisper_reaper() -> None:
    """Background thread: evicts idle faster-whisper models to free RAM."""
    import gc

    while True:
        time.sleep(60)
        now = time.time()
        evicted: list[tuple] = []
        with _FASTER_WHISPER_LOCK:
            for key, entry in list(_FASTER_WHISPER_STATE.items()):
                if entry.get("model") is None:
                    continue
                idle_timeout = entry.get("idle_timeout", 300)
                if idle_timeout <= 0:
                    continue
                elapsed = now - entry.get("last_used", now)
                if elapsed >= idle_timeout:
                    entry["model"] = None
                    evicted.append(key)
        for key in evicted:
            print(
                f"faster-whisper reaper: evicted idle model {key[1]} (>{idle_timeout}s idle)",
                flush=True,
            )
        if evicted:
            gc.collect()


def _load_whisper_json(audio_path: str, output_dir: str, stdout: str) -> dict[str, object]:
    candidates = sorted(Path(output_dir).glob("*.json"))
    if candidates:
        return json.loads(candidates[0].read_text(encoding="utf-8"))
    if stdout.strip().startswith("{"):
        return json.loads(stdout)
    expected = Path(output_dir) / f"{Path(audio_path).stem}.json"
    raise RuntimeError(f"Whisper did not produce JSON output at {expected}")


def _logprob_to_confidence(logprob: float | None) -> float | None:
    """avg_logprob (log-prob médio, geralmente negativo) -> confiança 0..1.

    exp(logprob) é uma aproximação calibrada o bastante para triagem:
    -0.2 -> 0.82, -0.7 -> 0.50, -1.5 -> 0.22. None se indisponível."""
    if logprob is None:
        return None
    try:
        return max(0.0, min(1.0, math.exp(float(logprob))))
    except (ValueError, OverflowError):
        return None


def _is_low_quality(text: str, mean_logprob: float | None, max_no_speech: float | None) -> bool:
    """Decide se a transcrição é confiável o bastante pra mandar pro cérebro.

    Limiares ajustáveis por env; defaults conservadores pensados em áudios de
    voz curtos pt-BR. Vazio sempre é baixa qualidade."""
    if not text.strip():
        return True
    min_logprob = float(os.getenv("STT_MIN_AVG_LOGPROB", "-1.0"))
    max_no_speech_th = float(os.getenv("STT_MAX_NO_SPEECH_PROB", "0.6"))
    if mean_logprob is not None and mean_logprob < min_logprob:
        return True
    if max_no_speech is not None and max_no_speech > max_no_speech_th:
        return True
    return False


def _safe_unlink(path: str) -> None:
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass


def _convert_to_mono_wav(audio_path: str, sampling_rate: int) -> str:
    with tempfile.NamedTemporaryFile(prefix="nexus-vad-source-", suffix=".wav", delete=False) as output:
        output_path = output.name
    try:
        subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-i",
                audio_path,
                "-ac",
                "1",
                "-ar",
                str(sampling_rate),
                "-f",
                "wav",
                output_path,
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        return output_path
    except Exception:
        _safe_unlink(output_path)
        raise


def _read_wav_tensor(path: str):
    import numpy as np
    import torch

    with wave.open(path, "rb") as wav_file:
        frames = wav_file.readframes(wav_file.getnframes())
        samples = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    return torch.from_numpy(samples)


def _write_wav_tensor(samples, sampling_rate: int) -> str:
    import numpy as np

    with tempfile.NamedTemporaryFile(prefix="nexus-vad-", suffix=".wav", delete=False) as output:
        output_path = output.name
    pcm = np.clip(samples.detach().cpu().numpy(), -1.0, 1.0)
    pcm = (pcm * 32767.0).astype(np.int16)
    with wave.open(output_path, "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(sampling_rate)
        wav_file.writeframes(pcm.tobytes())
    return output_path
