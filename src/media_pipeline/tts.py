"""Pluggable Text-to-Speech (TTS) provider interfaces and implementations."""

from __future__ import annotations

import array
import hashlib
import json
import math
import os
import urllib.error
import urllib.request
import wave
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable


class TTSError(RuntimeError):
    """Raised when speech synthesis fails."""


@dataclass(frozen=True)
class AudioAsset:
    """Metadata describing a synthesized audio track on disk."""

    path: Path
    duration_sec: float
    sample_rate: int
    channels: int


class TTSProvider(ABC):
    """Abstract interface for voice synthesis backends."""

    @abstractmethod
    def synthesize(self, text: str, duration_sec: float, output_path: Path) -> AudioAsset:
        """Generate an audio track for ``text`` at ``output_path``."""


class SynthToneTTSProvider(TTSProvider):
    """Offline deterministic harmonic synthesizer for CI and zero-API-key runs.

    Generates valid 16-bit PCM WAV files using only the Python standard library.
    Each word in ``text`` shapes a gentle rhythmic phrase envelope across a warm
    pentatonic harmonic bed so output tracks have realistic speech-like cadence
    and exact duration matching.
    """

    _PENTATONIC_HZ = (220.0, 246.94, 293.66, 329.63, 392.0, 440.0)

    def __init__(
        self,
        *,
        sample_rate: int = 48_000,
        channels: int = 1,
        amplitude: float = 0.28,
    ) -> None:
        if sample_rate < 8_000:
            raise ValueError(f"sample_rate must be >= 8000, got {sample_rate}")
        if channels not in (1, 2):
            raise ValueError(f"channels must be 1 or 2, got {channels}")
        if not (0.01 <= amplitude <= 0.95):
            raise ValueError(f"amplitude must be in [0.01, 0.95], got {amplitude}")
        self.sample_rate = sample_rate
        self.channels = channels
        self.amplitude = amplitude

    def _base_frequency(self, text: str) -> float:
        digest = hashlib.sha256(text.encode("utf-8")).digest()
        return self._PENTATONIC_HZ[digest[0] % len(self._PENTATONIC_HZ)]

    def synthesize(self, text: str, duration_sec: float, output_path: Path) -> AudioAsset:
        if duration_sec <= 0:
            raise TTSError(f"duration_sec must be positive, got {duration_sec}")

        target = Path(output_path)
        target.parent.mkdir(parents=True, exist_ok=True)

        total_frames = max(1, int(round(duration_sec * self.sample_rate)))
        base_hz = self._base_frequency(text)
        word_count = max(1, len(text.split()))
        cadence_hz = max(1.2, min(4.5, word_count / max(duration_sec, 0.5)))

        fade_frames = min(int(self.sample_rate * 0.04), total_frames // 4)
        max_int16 = 32767.0
        two_pi = 2.0 * math.pi
        inv_sr = 1.0 / self.sample_rate

        samples = array.array("h")
        append = samples.append

        for i in range(total_frames):
            t = i * inv_sr
            # Smooth word-cadence modulation between 0.45 and 1.0
            cadence_env = 0.725 + 0.275 * math.sin(two_pi * cadence_hz * t)

            # Soft attack and release fades to avoid clicks at scene cuts
            if fade_frames > 0 and i < fade_frames:
                edge_env = i / fade_frames
            elif fade_frames > 0 and i >= total_frames - fade_frames:
                edge_env = (total_frames - 1 - i) / fade_frames
            else:
                edge_env = 1.0

            # Warm fundamental + 2nd/3rd harmonics
            wave_val = (
                0.65 * math.sin(two_pi * base_hz * t)
                + 0.25 * math.sin(two_pi * (base_hz * 1.5) * t)
                + 0.10 * math.sin(two_pi * (base_hz * 2.0) * t)
            )
            pcm = int(max(-1.0, min(1.0, wave_val * self.amplitude * cadence_env * edge_env)) * max_int16)

            if self.channels == 1:
                append(pcm)
            else:
                append(pcm)
                append(pcm)

        with wave.open(str(target), "wb") as wav_file:
            wav_file.setnchannels(self.channels)
            wav_file.setsampwidth(2)  # 16-bit PCM
            wav_file.setframerate(self.sample_rate)
            wav_file.writeframes(samples.tobytes())

        actual_duration = total_frames / self.sample_rate
        return AudioAsset(
            path=target,
            duration_sec=actual_duration,
            sample_rate=self.sample_rate,
            channels=self.channels,
        )


PayloadBuilder = Callable[[str, str, str], dict[str, Any]]


def _default_payload_builder(text: str, model: str, voice: str) -> dict[str, Any]:
    return {
        "model": model,
        "voice": voice,
        "input": text,
        "response_format": "wav",
    }


class HttpTTSProvider(TTSProvider):
    """Pluggable HTTP adapter for external neural TTS APIs.

    API credentials are read strictly from an environment variable (never
    hardcoded or serialized into storyboard files). Any neural TTS service
    returning raw WAV/MP3 audio bytes can be integrated by supplying
    ``endpoint_url`` and an optional ``payload_builder``.
    """

    def __init__(
        self,
        *,
        endpoint_url: str,
        api_key_env: str = "TTS_API_KEY",
        model: str = "neural-tts-1",
        voice: str = "alloy",
        timeout_sec: float = 30.0,
        auth_header: str = "Authorization",
        auth_prefix: str = "Bearer ",
        payload_builder: PayloadBuilder | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        if not endpoint_url.startswith(("https://", "http://")):
            raise ValueError(f"endpoint_url must be an HTTP(S) URL, got {endpoint_url!r}")
        if not api_key_env.strip():
            raise ValueError("api_key_env must be a non-empty environment variable name.")

        self.endpoint_url = endpoint_url
        self.api_key_env = api_key_env
        self.model = model
        self.voice = voice
        self.timeout_sec = timeout_sec
        self.auth_header = auth_header
        self.auth_prefix = auth_prefix
        self.payload_builder = payload_builder or _default_payload_builder
        self.extra_headers = dict(extra_headers or {})

    def _resolve_api_key(self) -> str:
        api_key = os.environ.get(self.api_key_env, "").strip()
        if not api_key:
            raise TTSError(
                f"Missing TTS API key: set environment variable '{self.api_key_env}' "
                "before using HttpTTSProvider."
            )
        return api_key

    def build_request(self, text: str) -> urllib.request.Request:
        api_key = self._resolve_api_key()
        body = json.dumps(self.payload_builder(text, self.model, self.voice)).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            self.auth_header: f"{self.auth_prefix}{api_key}",
            **self.extra_headers,
        }
        return urllib.request.Request(
            self.endpoint_url,
            data=body,
            headers=headers,
            method="POST",
        )

    def synthesize(self, text: str, duration_sec: float, output_path: Path) -> AudioAsset:
        target = Path(output_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        request = self.build_request(text)

        try:
            with urllib.request.urlopen(request, timeout=self.timeout_sec) as response:
                audio_bytes = response.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:300]
            raise TTSError(f"HTTP TTS request failed with status {exc.code}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise TTSError(f"HTTP TTS network error: {exc.reason}") from exc

        if not audio_bytes:
            raise TTSError("HTTP TTS endpoint returned an empty response body.")

        target.write_bytes(audio_bytes)

        # Inspect WAV header if response is RIFF/WAVE; otherwise return requested estimate
        sample_rate = 48_000
        channels = 1
        measured_duration = duration_sec
        if audio_bytes[:4] == b"RIFF":
            try:
                with wave.open(str(target), "rb") as wav_file:
                    sample_rate = wav_file.getframerate()
                    channels = wav_file.getnchannels()
                    measured_duration = wav_file.getnframes() / float(sample_rate)
            except wave.Error:
                pass

        return AudioAsset(
            path=target,
            duration_sec=measured_duration,
            sample_rate=sample_rate,
            channels=channels,
        )
