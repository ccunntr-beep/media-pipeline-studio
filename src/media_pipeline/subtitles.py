"""SRT and styled ASS subtitle generation with timeline alignment and word wrapping."""

from __future__ import annotations

import textwrap
from dataclasses import dataclass
from typing import Sequence

from media_pipeline.models import Storyboard


@dataclass(frozen=True)
class SubtitleCue:
    """Single timed subtitle entry across a video timeline."""

    index: int
    scene_id: str
    start_sec: float
    end_sec: float
    lines: tuple[str, ...]
    accent_color: str = "#38BDF8"

    @property
    def srt_text(self) -> str:
        return "\n".join(self.lines)

    @property
    def ass_text(self) -> str:
        escaped = [_escape_ass_text(line) for line in self.lines]
        return r"\N".join(escaped)


def _escape_ass_text(text: str) -> str:
    return text.replace("\\", r"\\").replace("{", r"\{").replace("}", r"\}")


def hex_to_ass_bgr(hex_color: str, *, alpha: int = 0) -> str:
    """Convert '#RRGGBB' to ASS '&HAABBGGRR' color notation."""
    cleaned = hex_color.lstrip("#")
    if len(cleaned) != 6:
        raise ValueError(f"Expected 6-digit hex color, got {hex_color!r}")
    rr = cleaned[0:2].upper()
    gg = cleaned[2:4].upper()
    bb = cleaned[4:6].upper()
    return f"&H{alpha:02X}{bb}{gg}{rr}"


def format_srt_timestamp(seconds: float) -> str:
    """Format seconds as SRT timestamp ``HH:MM:SS,mmm``."""
    total_ms = max(0, int(round(seconds * 1000.0)))
    hours, rem = divmod(total_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, millis = divmod(rem, 1_000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def format_ass_timestamp(seconds: float) -> str:
    """Format seconds as ASS timestamp ``H:MM:SS.cc`` (centiseconds)."""
    total_cs = max(0, int(round(seconds * 100.0)))
    hours, rem = divmod(total_cs, 360_000)
    minutes, rem = divmod(rem, 6_000)
    secs, centis = divmod(rem, 100)
    return f"{hours:d}:{minutes:02d}:{secs:02d}.{centis:02d}"


def wrap_caption(text: str, *, max_chars_per_line: int = 28) -> list[str]:
    """Wrap caption text cleanly on word boundaries."""
    cleaned = " ".join(text.split())
    if not cleaned:
        return []
    return textwrap.wrap(
        cleaned,
        width=max(8, max_chars_per_line),
        break_long_words=True,
        break_on_hyphens=False,
    )


def build_timeline_cues(
    storyboard: Storyboard,
    *,
    scene_durations: Sequence[float] | None = None,
    max_chars_per_line: int | None = None,
    max_lines_per_cue: int = 2,
) -> list[SubtitleCue]:
    """Compute aligned multi-scene subtitle cues across the full timeline.

    If a scene's wrapped caption exceeds ``max_lines_per_cue``, it is split
    proportionally by character count across sequential sub-cues within the
    scene's time window so captions stay legible on mobile screens.
    """
    durations = (
        list(scene_durations)
        if scene_durations is not None
        else [scene.duration_sec for scene in storyboard.scenes]
    )
    if len(durations) != len(storyboard.scenes):
        raise ValueError(
            f"scene_durations length ({len(durations)}) must match scenes ({len(storyboard.scenes)})."
        )

    line_width = max_chars_per_line or (24 if storyboard.aspect_ratio == "9:16" else 42)
    cues: list[SubtitleCue] = []
    cursor = 0.0
    cue_index = 1

    for scene, duration in zip(storyboard.scenes, durations):
        scene_start = cursor
        scene_end = cursor + float(duration)
        cursor = scene_end

        wrapped_lines = wrap_caption(scene.caption, max_chars_per_line=line_width)
        if not wrapped_lines:
            continue

        # Partition wrapped lines into chunks of at most max_lines_per_cue
        chunks = [
            tuple(wrapped_lines[i : i + max_lines_per_cue])
            for i in range(0, len(wrapped_lines), max_lines_per_cue)
        ]
        if len(chunks) == 1:
            cues.append(
                SubtitleCue(
                    index=cue_index,
                    scene_id=scene.id,
                    start_sec=scene_start,
                    end_sec=scene_end,
                    lines=chunks[0],
                    accent_color=scene.accent_color,
                )
            )
            cue_index += 1
            continue

        weights = [max(1, sum(len(line) for line in chunk)) for chunk in chunks]
        total_weight = float(sum(weights))
        sub_cursor = scene_start
        for chunk_idx, (chunk, weight) in enumerate(zip(chunks, weights)):
            if chunk_idx == len(chunks) - 1:
                sub_end = scene_end
            else:
                sub_end = sub_cursor + float(duration) * (weight / total_weight)
            cues.append(
                SubtitleCue(
                    index=cue_index,
                    scene_id=scene.id,
                    start_sec=sub_cursor,
                    end_sec=sub_end,
                    lines=chunk,
                    accent_color=scene.accent_color,
                )
            )
            cue_index += 1
            sub_cursor = sub_end

    return cues


def generate_srt(cues: Sequence[SubtitleCue]) -> str:
    """Serialize subtitle cues to SubRip (.srt) format."""
    blocks: list[str] = []
    for cue in cues:
        start = format_srt_timestamp(cue.start_sec)
        end = format_srt_timestamp(cue.end_sec)
        blocks.append(f"{cue.index}\n{start} --> {end}\n{cue.srt_text}\n")
    return "\n".join(blocks)


def generate_ass(
    storyboard: Storyboard,
    cues: Sequence[SubtitleCue],
    *,
    font_name: str = "DejaVu Sans",
) -> str:
    """Serialize subtitle cues to styled Advanced SubStation Alpha (.ass) format."""
    width, height = storyboard.resolution
    is_vertical = storyboard.aspect_ratio == "9:16"
    font_size = 64 if is_vertical else 52
    margin_h = 90 if is_vertical else 140
    margin_v = 260 if is_vertical else 110
    outline = 4

    primary_color = "&H00FFFFFF"
    secondary_color = hex_to_ass_bgr(storyboard.scenes[0].accent_color)
    outline_color = "&H0010141C"
    back_color = "&H64000000"

    header = [
        "[Script Info]",
        f"Title: {storyboard.title}",
        "ScriptType: v4.00+",
        f"PlayResX: {width}",
        f"PlayResY: {height}",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
        "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Default,{font_name},{font_size},{primary_color},{secondary_color},"
        f"{outline_color},{back_color},1,0,0,0,100,100,0,0,1,{outline},1,2,"
        f"{margin_h},{margin_h},{margin_v},1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]

    events: list[str] = []
    for cue in cues:
        start = format_ass_timestamp(cue.start_sec)
        end = format_ass_timestamp(cue.end_sec)
        events.append(f"Dialogue: 0,{start},{end},Default,{cue.scene_id},0,0,0,,{cue.ass_text}")

    return "\n".join(header + events) + "\n"
