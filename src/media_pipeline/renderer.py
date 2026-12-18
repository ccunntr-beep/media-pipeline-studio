"""Programmatic FFmpeg video assembly, audio loudness normalization, and ffprobe verification."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from media_pipeline.models import Scene, Storyboard
from media_pipeline.subtitles import SubtitleCue, build_timeline_cues, generate_ass, generate_srt
from media_pipeline.tts import AudioAsset, SynthToneTTSProvider, TTSProvider

SubtitleMode = Literal["auto", "burn", "embed", "none"]
EffectiveSubtitleMode = Literal["burned_in", "embedded_mov_text", "none"]

_CANDIDATE_FONTS = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
)


class RenderError(RuntimeError):
    """Raised when FFmpeg rendering or ffprobe verification fails."""


@dataclass(frozen=True)
class FFmpegCapabilities:
    """Detected FFmpeg binary paths and compiled filter capabilities."""

    ffmpeg_bin: str
    ffprobe_bin: str
    has_drawbox: bool
    has_drawtext: bool
    has_ass: bool
    has_subtitles: bool
    has_loudnorm: bool
    has_fade: bool
    font_path: str | None


@dataclass(frozen=True)
class RenderConfig:
    """Configuration options controlling FFmpeg encoding and pipeline behavior."""

    ffmpeg_bin: str | None = None
    ffprobe_bin: str | None = None
    video_preset: str = "veryfast"
    crf: int = 23
    audio_bitrate: str = "192k"
    normalize_loudness: bool = True
    subtitle_mode: SubtitleMode = "auto"
    keep_workdir: bool = False


@dataclass(frozen=True)
class ProbeMetadata:
    """Structured media metadata extracted via ffprobe."""

    path: Path
    file_size_bytes: int
    duration_sec: float
    width: int
    height: int
    video_codec: str
    audio_codec: str
    pixel_format: str
    fps: float
    subtitle_codecs: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "path": str(self.path),
            "file_size_bytes": self.file_size_bytes,
            "duration_sec": round(self.duration_sec, 3),
            "width": self.width,
            "height": self.height,
            "video_codec": self.video_codec,
            "audio_codec": self.audio_codec,
            "pixel_format": self.pixel_format,
            "fps": round(self.fps, 3),
            "subtitle_codecs": list(self.subtitle_codecs),
        }


@dataclass(frozen=True)
class RenderResult:
    """Outcome of a complete storyboard render and ffprobe verification pass."""

    output_path: Path
    srt_path: Path
    ass_path: Path
    subtitle_mode: EffectiveSubtitleMode
    loudness_normalized: bool
    cues: tuple[SubtitleCue, ...]
    audio_assets: tuple[AudioAsset, ...]
    probe: ProbeMetadata
    ffmpeg_command: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "output_path": str(self.output_path),
            "srt_path": str(self.srt_path),
            "ass_path": str(self.ass_path),
            "subtitle_mode": self.subtitle_mode,
            "loudness_normalized": self.loudness_normalized,
            "cue_count": len(self.cues),
            "scene_count": len(self.audio_assets),
            "probe": self.probe.to_dict(),
        }


def resolve_binary(name: str, explicit: str | None = None) -> str:
    """Locate an executable by explicit path, PATH lookup, or Homebrew default."""
    if explicit:
        explicit_path = Path(explicit)
        if explicit_path.is_file():
            return str(explicit_path)
        found = shutil.which(explicit)
        if found:
            return found
        raise RenderError(f"Requested {name} binary not found: {explicit!r}")

    found = shutil.which(name)
    if found:
        return found

    homebrew_candidate = Path("/opt/homebrew/bin") / name
    if homebrew_candidate.is_file():
        return str(homebrew_candidate)

    raise RenderError(f"Could not find '{name}' on PATH or in /opt/homebrew/bin.")


def _find_system_font() -> str | None:
    for candidate in _CANDIDATE_FONTS:
        if Path(candidate).is_file():
            return candidate
    return None


def detect_ffmpeg_capabilities(
    *,
    ffmpeg_bin: str | None = None,
    ffprobe_bin: str | None = None,
) -> FFmpegCapabilities:
    """Inspect the local FFmpeg build for available video/audio/subtitle filters."""
    resolved_ffmpeg = resolve_binary("ffmpeg", ffmpeg_bin)
    resolved_ffprobe = resolve_binary("ffprobe", ffprobe_bin)

    proc = subprocess.run(
        [resolved_ffmpeg, "-hide_banner", "-filters"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RenderError(f"Failed to query FFmpeg filters: {proc.stderr.strip()}")

    available_filters: set[str] = set()
    for line in proc.stdout.splitlines():
        parts = line.strip().split()
        if len(parts) >= 3 and "->" in parts[2]:
            available_filters.add(parts[1])

    return FFmpegCapabilities(
        ffmpeg_bin=resolved_ffmpeg,
        ffprobe_bin=resolved_ffprobe,
        has_drawbox="drawbox" in available_filters,
        has_drawtext="drawtext" in available_filters,
        has_ass="ass" in available_filters,
        has_subtitles="subtitles" in available_filters,
        has_loudnorm="loudnorm" in available_filters,
        has_fade="fade" in available_filters,
        font_path=_find_system_font(),
    )


def _escape_filter_path(path: Path) -> str:
    text = str(path.resolve())
    return text.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")


def _escape_drawtext(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace(":", "\\:")
        .replace("'", "\\'")
        .replace("%", "\\%")
    )


def _hex_to_ffmpeg_color(hex_color: str) -> str:
    return f"0x{hex_color.lstrip('#').upper()}"


def _parse_frame_rate(raw: str) -> float:
    if not raw or raw == "0/0":
        return 0.0
    if "/" in raw:
        num, den = raw.split("/", 1)
        den_val = float(den)
        return float(num) / den_val if den_val != 0 else 0.0
    return float(raw)


def probe_media(path: str | Path, *, ffprobe_bin: str | None = None) -> ProbeMetadata:
    """Inspect a rendered media container using ffprobe and return typed metadata."""
    target = Path(path)
    if not target.is_file():
        raise RenderError(f"Cannot probe missing output file: {target}")

    resolved_ffprobe = resolve_binary("ffprobe", ffprobe_bin)
    proc = subprocess.run(
        [
            resolved_ffprobe,
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(target),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RenderError(f"ffprobe failed on {target}: {proc.stderr.strip()}")

    payload = json.loads(proc.stdout)
    streams = payload.get("streams", [])
    fmt = payload.get("format", {})

    video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    subtitle_codecs = tuple(
        str(s.get("codec_name", ""))
        for s in streams
        if s.get("codec_type") == "subtitle"
    )

    if not video_stream:
        raise RenderError(f"Rendered file {target} contains no video stream.")
    if not audio_stream:
        raise RenderError(f"Rendered file {target} contains no audio stream.")

    duration = float(fmt.get("duration") or video_stream.get("duration") or 0.0)
    fps = _parse_frame_rate(
        str(video_stream.get("avg_frame_rate") or video_stream.get("r_frame_rate") or "0/1")
    )

    return ProbeMetadata(
        path=target,
        file_size_bytes=target.stat().st_size,
        duration_sec=duration,
        width=int(video_stream["width"]),
        height=int(video_stream["height"]),
        video_codec=str(video_stream.get("codec_name", "")),
        audio_codec=str(audio_stream.get("codec_name", "")),
        pixel_format=str(video_stream.get("pix_fmt", "")),
        fps=fps,
        subtitle_codecs=subtitle_codecs,
    )


class MediaRenderer:
    """Declarative storyboard-to-MP4 rendering engine."""

    def __init__(
        self,
        *,
        tts_provider: TTSProvider | None = None,
        config: RenderConfig | None = None,
    ) -> None:
        self.tts_provider = tts_provider or SynthToneTTSProvider()
        self.config = config or RenderConfig()
        self.capabilities = detect_ffmpeg_capabilities(
            ffmpeg_bin=self.config.ffmpeg_bin,
            ffprobe_bin=self.config.ffprobe_bin,
        )

    def _resolve_subtitle_mode(self) -> EffectiveSubtitleMode:
        requested = self.config.subtitle_mode
        if requested == "none":
            return "none"
        if requested == "burn":
            if not self.capabilities.has_ass:
                raise RenderError(
                    "subtitle_mode='burn' requires FFmpeg compiled with libass ('ass' filter), "
                    "which is not present in this FFmpeg build."
                )
            return "burned_in"
        if requested == "embed":
            return "embedded_mov_text"
        # auto: prefer burned-in ASS when libass is available, otherwise embed mov_text
        return "burned_in" if self.capabilities.has_ass else "embedded_mov_text"

    def _build_scene_video_chain(
        self,
        *,
        storyboard: Storyboard,
        scene: Scene,
        index: int,
        total_scenes: int,
        duration_sec: float,
    ) -> str:
        width, height = storyboard.resolution
        bg = _hex_to_ffmpeg_color(scene.background_color)
        accent = _hex_to_ffmpeg_color(scene.accent_color)

        filters: list[str] = [
            f"color=c={bg}:s={width}x{height}:r={storyboard.fps}:d={duration_sec:.4f}"
        ]

        if self.capabilities.has_drawbox:
            is_vertical = storyboard.aspect_ratio == "9:16"
            margin = 72 if is_vertical else 120
            top_bar_h = 18 if is_vertical else 14
            card_y = int(height * (0.20 if is_vertical else 0.16))
            card_h = int(height * (0.50 if is_vertical else 0.56))
            card_w = width - (2 * margin)
            progress_y = height - (96 if is_vertical else 72)
            progress_w = width - (2 * margin)
            filled_w = max(24, int(progress_w * ((index + 1) / total_scenes)))

            filters.extend(
                [
                    # Top accent bar
                    f"drawbox=x=0:y=0:w={width}:h={top_bar_h}:color={accent}@0.95:t=fill",
                    # Translucent content card
                    f"drawbox=x={margin}:y={card_y}:w={card_w}:h={card_h}:color=0x000000@0.22:t=fill",
                    # Left vertical accent rail on the content card
                    f"drawbox=x={margin}:y={card_y}:w=12:h={card_h}:color={accent}@0.95:t=fill",
                    # Bottom progress track and scene progress fill
                    f"drawbox=x={margin}:y={progress_y}:w={progress_w}:h=10:color=0xFFFFFF@0.18:t=fill",
                    f"drawbox=x={margin}:y={progress_y}:w={filled_w}:h=10:color={accent}@0.95:t=fill",
                ]
            )

        if self.capabilities.has_drawtext and self.capabilities.font_path:
            is_vertical = storyboard.aspect_ratio == "9:16"
            margin = 72 if is_vertical else 120
            badge_y = int(height * (0.24 if is_vertical else 0.21))
            title_y = int(height * (0.31 if is_vertical else 0.30))
            badge_text = _escape_drawtext(f"SCENE {index + 1:02d} / {total_scenes:02d}  |  {scene.id.upper()}")
            title_text = _escape_drawtext(storyboard.title)
            font_escaped = _escape_filter_path(Path(self.capabilities.font_path))

            filters.extend(
                [
                    (
                        f"drawtext=fontfile='{font_escaped}':text='{badge_text}':"
                        f"fontcolor={accent}:fontsize={30 if is_vertical else 28}:"
                        f"x={margin + 36}:y={badge_y}"
                    ),
                    (
                        f"drawtext=fontfile='{font_escaped}':text='{title_text}':"
                        f"fontcolor=0xFFFFFF:fontsize={44 if is_vertical else 48}:"
                        f"x={margin + 36}:y={title_y}"
                    ),
                ]
            )

        if self.capabilities.has_fade and duration_sec >= 0.6:
            fade_dur = min(0.2, duration_sec * 0.15)
            fade_out_start = max(0.0, duration_sec - fade_dur)
            filters.append(f"fade=t=in:st=0:d={fade_dur:.3f}")
            filters.append(f"fade=t=out:st={fade_out_start:.3f}:d={fade_dur:.3f}")

        return ",".join(filters) + f"[v{index}]"

    def render(self, storyboard: Storyboard, output_path: str | Path) -> RenderResult:
        """Render a validated storyboard to an H.264/AAC MP4 and verify with ffprobe."""
        out_mp4 = Path(output_path).resolve()
        out_mp4.parent.mkdir(parents=True, exist_ok=True)
        srt_path = out_mp4.with_suffix(".srt")
        ass_path = out_mp4.with_suffix(".ass")

        effective_sub_mode = self._resolve_subtitle_mode()
        use_loudnorm = self.config.normalize_loudness and self.capabilities.has_loudnorm

        tmp_ctx = (
            None
            if self.config.keep_workdir
            else tempfile.TemporaryDirectory(prefix="media_pipeline_")
        )
        workdir = (
            out_mp4.parent / f"{out_mp4.stem}_work"
            if self.config.keep_workdir
            else Path(tmp_ctx.name)  # type: ignore[union-attr]
        )
        workdir.mkdir(parents=True, exist_ok=True)

        try:
            # 1. Synthesize per-scene audio tracks
            audio_assets: list[AudioAsset] = []
            scene_durations: list[float] = []
            for idx, scene in enumerate(storyboard.scenes):
                wav_path = workdir / f"scene_{idx:03d}_{scene.id}.wav"
                asset = self.tts_provider.synthesize(scene.narration, scene.duration_sec, wav_path)
                audio_assets.append(asset)
                scene_durations.append(max(scene.duration_sec, asset.duration_sec))

            # 2. Generate timeline-aligned SRT and styled ASS subtitle files
            cues = build_timeline_cues(storyboard, scene_durations=scene_durations)
            srt_path.write_text(generate_srt(cues), encoding="utf-8")
            ass_path.write_text(generate_ass(storyboard, cues), encoding="utf-8")

            # 3. Assemble FFmpeg filtergraph (visual cards + audio concat + loudness + subtitles)
            scene_count = len(storyboard.scenes)
            filter_parts: list[str] = []

            for idx, (scene, dur) in enumerate(zip(storyboard.scenes, scene_durations)):
                filter_parts.append(
                    self._build_scene_video_chain(
                        storyboard=storyboard,
                        scene=scene,
                        index=idx,
                        total_scenes=scene_count,
                        duration_sec=dur,
                    )
                )

            video_concat_inputs = "".join(f"[v{i}]" for i in range(scene_count))
            filter_parts.append(f"{video_concat_inputs}concat=n={scene_count}:v=1:a=0[vconcat]")

            if effective_sub_mode == "burned_in":
                escaped_ass = _escape_filter_path(ass_path)
                filter_parts.append(f"[vconcat]ass='{escaped_ass}',format=yuv420p[vout]")
            else:
                filter_parts.append("[vconcat]format=yuv420p[vout]")

            audio_concat_inputs = "".join(f"[{i}:a]" for i in range(scene_count))
            filter_parts.append(f"{audio_concat_inputs}concat=n={scene_count}:v=0:a=1[aconcat]")

            if use_loudnorm:
                filter_parts.append("[aconcat]loudnorm=I=-16:TP=-1.5:LRA=11[aout]")
            else:
                filter_parts.append("[aconcat]volume=1.0[aout]")

            filter_complex = ";".join(filter_parts)

            # 4. Build and run FFmpeg command
            cmd: list[str] = [self.capabilities.ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error"]
            for asset in audio_assets:
                cmd.extend(["-i", str(asset.path)])

            subtitle_input_idx: int | None = None
            if effective_sub_mode == "embedded_mov_text":
                subtitle_input_idx = scene_count
                cmd.extend(["-i", str(srt_path)])

            cmd.extend(
                [
                    "-filter_complex",
                    filter_complex,
                    "-map",
                    "[vout]",
                    "-map",
                    "[aout]",
                ]
            )

            if subtitle_input_idx is not None:
                cmd.extend(
                    [
                        "-map",
                        f"{subtitle_input_idx}:s:0",
                        "-c:s",
                        "mov_text",
                        "-metadata:s:s:0",
                        "language=eng",
                    ]
                )

            cmd.extend(
                [
                    "-c:v",
                    "libx264",
                    "-preset",
                    self.config.video_preset,
                    "-crf",
                    str(self.config.crf),
                    "-pix_fmt",
                    "yuv420p",
                    "-r",
                    str(storyboard.fps),
                    "-c:a",
                    "aac",
                    "-ar",
                    "48000",
                    "-b:a",
                    self.config.audio_bitrate,
                    "-movflags",
                    "+faststart",
                    "-shortest",
                    str(out_mp4),
                ]
            )

            proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
            if proc.returncode != 0:
                raise RenderError(
                    f"FFmpeg exited with code {proc.returncode}:\n{proc.stderr.strip()}"
                )

            # 5. Verify rendered MP4 via ffprobe
            probe = probe_media(out_mp4, ffprobe_bin=self.capabilities.ffprobe_bin)
            self._verify_probe(storyboard, probe)

            return RenderResult(
                output_path=out_mp4,
                srt_path=srt_path,
                ass_path=ass_path,
                subtitle_mode=effective_sub_mode,
                loudness_normalized=use_loudnorm,
                cues=tuple(cues),
                audio_assets=tuple(audio_assets),
                probe=probe,
                ffmpeg_command=tuple(cmd),
            )
        finally:
            if tmp_ctx is not None:
                tmp_ctx.cleanup()

    @staticmethod
    def _verify_probe(storyboard: Storyboard, probe: ProbeMetadata) -> None:
        if probe.file_size_bytes <= 0:
            raise RenderError(f"Output file is empty: {probe.path}")
        if (probe.width, probe.height) != storyboard.resolution:
            raise RenderError(
                f"Output resolution mismatch: expected {storyboard.resolution}, "
                f"got {(probe.width, probe.height)}."
            )
        if probe.video_codec != "h264":
            raise RenderError(f"Expected h264 video codec, got {probe.video_codec!r}.")
        if probe.audio_codec != "aac":
            raise RenderError(f"Expected aac audio codec, got {probe.audio_codec!r}.")
