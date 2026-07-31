import unittest

from nexus_core.transcription import (
    FasterWhisperPythonProvider,
    LocalWhisperCommandProvider,
    LocalWhisperPythonProvider,
    MissingTranscriptionProvider,
    build_transcription_service_from_env,
)


class TranscriptionConfigTests(unittest.TestCase):
    def test_builds_local_whisper_command_provider_from_env(self):
        service = build_transcription_service_from_env(
            {
                "STT_PROVIDER": "local-whisper-command",
                "LOCAL_WHISPER_COMMAND": "whisper",
                "LOCAL_WHISPER_MODEL": "large-v3-turbo",
                "LOCAL_WHISPER_LANGUAGE": "pt",
                "LOCAL_WHISPER_MODEL_DIR": "/models/whisper",
                "STT_LANGUAGE_HINT": "pt-BR",
            }
        )

        self.assertIsInstance(service.provider, LocalWhisperCommandProvider)
        self.assertEqual(service.provider.model, "large-v3-turbo")
        self.assertEqual(service.provider.language, "pt")
        self.assertEqual(service.provider.model_dir, "/models/whisper")
        self.assertEqual(service.language_hint, "pt-BR")

    def test_builds_local_whisper_python_provider_from_env(self):
        service = build_transcription_service_from_env(
            {
                "STT_PROVIDER": "local-whisper-python",
                "LOCAL_WHISPER_MODEL": "large-v3-turbo",
                "LOCAL_WHISPER_LANGUAGE": "pt",
                "LOCAL_WHISPER_MODEL_DIR": "/models/whisper",
                "LOCAL_WHISPER_DEVICE": "cpu",
                "LOCAL_WHISPER_PRELOAD": "false",
                "LOCAL_WHISPER_TORCH_THREADS": "4",
                "VAD_ENABLED": "true",
                "SILERO_VAD_THRESHOLD": "0.45",
                "SILERO_VAD_MIN_SPEECH_SECONDS": "0.4",
                "SILERO_VAD_MIN_SILENCE_MS": "150",
                "SILERO_VAD_SPEECH_PAD_MS": "220",
                "SILERO_VAD_SAMPLING_RATE": "16000",
            }
        )

        self.assertIsInstance(service.provider, LocalWhisperPythonProvider)
        self.assertEqual(service.provider.model, "large-v3-turbo")
        self.assertEqual(service.provider.language, "pt")
        self.assertEqual(service.provider.model_dir, "/models/whisper")
        self.assertEqual(service.provider.device, "cpu")
        self.assertFalse(service.provider.preload)
        self.assertEqual(service.provider.torch_threads, 4)
        self.assertTrue(service.provider.vad_enabled)
        self.assertEqual(service.provider.vad_threshold, 0.45)
        self.assertEqual(service.provider.vad_min_speech_seconds, 0.4)
        self.assertEqual(service.provider.vad_min_silence_ms, 150)
        self.assertEqual(service.provider.vad_speech_pad_ms, 220)
        self.assertEqual(service.provider.vad_sampling_rate, 16000)

    def test_builds_local_faster_whisper_provider_from_env(self):
        service = build_transcription_service_from_env(
            {
                "STT_PROVIDER": "local-faster-whisper",
                "LOCAL_WHISPER_MODEL": "large-v3-turbo",
                "LOCAL_WHISPER_LANGUAGE": "pt",
                "LOCAL_WHISPER_MODEL_DIR": "/home/nexus/.cache/whisper",
                "LOCAL_WHISPER_DEVICE": "cpu",
                "LOCAL_WHISPER_COMPUTE_TYPE": "int8",
                "LOCAL_WHISPER_CPU_THREADS": "4",
                "LOCAL_WHISPER_NUM_WORKERS": "1",
                "LOCAL_WHISPER_IDLE_TIMEOUT_SECONDS": "300",
                "LOCAL_WHISPER_BEAM_SIZE": "5",
                "VAD_ENABLED": "true",
                "SILERO_VAD_THRESHOLD": "0.45",
                "SILERO_VAD_MIN_SPEECH_SECONDS": "0.4",
                "SILERO_VAD_MIN_SILENCE_MS": "150",
                "SILERO_VAD_SPEECH_PAD_MS": "220",
                "SILERO_VAD_SAMPLING_RATE": "16000",
            }
        )

        self.assertIsInstance(service.provider, FasterWhisperPythonProvider)
        self.assertEqual(service.provider.model, "large-v3-turbo")
        self.assertEqual(service.provider.language, "pt")
        self.assertEqual(service.provider.model_dir, "/home/nexus/.cache/whisper")
        self.assertEqual(service.provider.device, "cpu")
        self.assertEqual(service.provider.compute_type, "int8")
        self.assertEqual(service.provider.cpu_threads, 4)
        self.assertEqual(service.provider.num_workers, 1)
        self.assertEqual(service.provider.idle_timeout_seconds, 300)
        self.assertEqual(service.provider.beam_size, 5)
        self.assertTrue(service.provider.vad_enabled)
        self.assertEqual(service.provider.vad_threshold, 0.45)
        self.assertEqual(service.provider.vad_min_speech_seconds, 0.4)
        self.assertEqual(service.provider.vad_min_silence_ms, 150)
        self.assertEqual(service.provider.vad_speech_pad_ms, 220)
        self.assertEqual(service.provider.vad_sampling_rate, 16000)

    def test_missing_provider_remains_explicit_for_text_only_runtime(self):
        service = build_transcription_service_from_env({"STT_PROVIDER": "none"})

        self.assertIsInstance(service.provider, MissingTranscriptionProvider)


if __name__ == "__main__":
    unittest.main()
