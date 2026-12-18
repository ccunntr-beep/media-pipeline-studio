"""Unit tests for offline SynthToneTTSProvider and pluggable HttpTTSProvider."""

from __future__ import annotations

import array
import io
import os
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

from media_pipeline.tts import HttpTTSProvider, SynthToneTTSProvider, TTSError


class TestTTSProviders(unittest.TestCase):
    def test_synth_tone_generates_valid_pcm_wav(self) -> None:
        provider = SynthToneTTSProvider(sample_rate=48_000, channels=1)
        with tempfile.TemporaryDirectory() as tmpdir:
            wav_path = Path(tmpdir) / "scene_01.wav"
            asset = provider.synthesize(
                "Synthesizing a deterministic voice placeholder track.",
                duration_sec=1.5,
                output_path=wav_path,
            )

            self.assertTrue(wav_path.is_file())
            self.assertEqual(asset.sample_rate, 48_000)
            self.assertEqual(asset.channels, 1)
            self.assertAlmostEqual(asset.duration_sec, 1.5, places=3)

            with wave.open(str(wav_path), "rb") as wav_file:
                self.assertEqual(wav_file.getnchannels(), 1)
                self.assertEqual(wav_file.getsampwidth(), 2)
                self.assertEqual(wav_file.getframerate(), 48_000)
                self.assertEqual(wav_file.getnframes(), 72_000)
                raw = wav_file.readframes(4_800)

            samples = array.array("h")
            samples.frombytes(raw)
            peak = max(abs(s) for s in samples)
            self.assertGreater(peak, 500, "Synthesized audio should be non-silent.")

    def test_http_provider_requires_env_var(self) -> None:
        env_var = "TEST_MISSING_TTS_API_KEY_12345"
        os.environ.pop(env_var, None)
        provider = HttpTTSProvider(
            endpoint_url="https://api.example.test/v1/audio/speech",
            api_key_env=env_var,
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            with self.assertRaises(TTSError) as ctx:
                provider.synthesize("Hello world", 1.0, Path(tmpdir) / "out.wav")
        self.assertIn(env_var, str(ctx.exception))

    def test_http_provider_parses_returned_wav(self) -> None:
        env_var = "TEST_MOCK_TTS_API_KEY"
        synth = SynthToneTTSProvider(sample_rate=24_000, channels=1)

        with tempfile.TemporaryDirectory() as tmpdir:
            sample_wav = Path(tmpdir) / "fixture.wav"
            synth.synthesize("Fixture audio", 0.5, sample_wav)
            wav_bytes = sample_wav.read_bytes()

            class _FakeResponse(io.BytesIO):
                def __enter__(self) -> _FakeResponse:
                    return self

                def __exit__(self, *args: object) -> None:
                    self.close()

            provider = HttpTTSProvider(
                endpoint_url="https://api.example.test/v1/audio/speech",
                api_key_env=env_var,
                model="demo-neural-v1",
                voice="nova",
            )

            with mock.patch.dict(os.environ, {env_var: "sk-test-placeholder"}, clear=False):
                with mock.patch(
                    "urllib.request.urlopen",
                    return_value=_FakeResponse(wav_bytes),
                ) as mock_open:
                    out_path = Path(tmpdir) / "downloaded.wav"
                    asset = provider.synthesize("Hello neural TTS", 2.0, out_path)

            self.assertTrue(out_path.is_file())
            self.assertEqual(asset.sample_rate, 24_000)
            self.assertAlmostEqual(asset.duration_sec, 0.5, places=3)

            sent_req = mock_open.call_args[0][0]
            self.assertEqual(sent_req.get_header("Authorization"), "Bearer sk-test-placeholder")
            self.assertIn(b"demo-neural-v1", sent_req.data)


if __name__ == "__main__":
    unittest.main()
