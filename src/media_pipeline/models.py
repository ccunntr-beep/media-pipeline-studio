"""Typed storyboard schema models and strict JSON validation."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

AspectRatio = Literal["9:16", "16:9"]

ASPECT_RATIO_RESOLUTIONS: dict[AspectRatio, tuple[int, int]] = {
    "9:16": (1080, 1920),
    "16:9": (1920, 1080),
}

_HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
_SCENE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


class StoryboardValidationError(ValueError):
    """Raised when a storyboard payload fails schema validation."""


def _require_non_empty_str(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise StoryboardValidationError(f"Field '{field}' must be a non-empty string.")
    return value.strip()


def _require_hex_color(value: Any, field: str) -> str:
    raw = _require_non_empty_str(value, field)
    if not _HEX_COLOR_RE.match(raw):
        raise StoryboardValidationError(
            f"Field '{field}' must be a 6-digit hex color like '#0F172A', got {raw!r}."
        )
    return raw.upper()


def _require_positive_float(value: Any, field: str, *, max_value: float = 600.0) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise StoryboardValidationError(f"Field '{field}' must be a number.")
    parsed = float(value)
    if parsed <= 0.0 or parsed > max_value:
        raise StoryboardValidationError(
            f"Field '{field}' must be in (0, {max_value}], got {parsed}."
        )
    return parsed


def _require_fps(value: Any, field: str = "fps") -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise StoryboardValidationError(f"Field '{field}' must be an integer.")
    if value < 1 or value > 120:
        raise StoryboardValidationError(f"Field '{field}' must be between 1 and 120, got {value}.")
    return value


@dataclass(frozen=True)
class Scene:
    """Single timeline unit within a declarative storyboard."""

    id: str
    narration: str
    caption: str
    background_color: str
    duration_sec: float
    accent_color: str

    @classmethod
    def from_dict(cls, data: Any, *, index: int = 0) -> Scene:
        if not isinstance(data, dict):
            raise StoryboardValidationError(f"scenes[{index}] must be a JSON object.")

        prefix = f"scenes[{index}]"
        scene_id = _require_non_empty_str(data.get("id"), f"{prefix}.id")
        if not _SCENE_ID_RE.match(scene_id):
            raise StoryboardValidationError(
                f"Field '{prefix}.id' must match {_SCENE_ID_RE.pattern}, got {scene_id!r}."
            )

        narration = _require_non_empty_str(data.get("narration"), f"{prefix}.narration")
        caption = _require_non_empty_str(data.get("caption"), f"{prefix}.caption")
        background_color = _require_hex_color(
            data.get("background_color"), f"{prefix}.background_color"
        )
        accent_color = _require_hex_color(data.get("accent_color"), f"{prefix}.accent_color")
        duration_sec = _require_positive_float(data.get("duration_sec"), f"{prefix}.duration_sec")

        return cls(
            id=scene_id,
            narration=narration,
            caption=caption,
            background_color=background_color,
            duration_sec=duration_sec,
            accent_color=accent_color,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "narration": self.narration,
            "caption": self.caption,
            "background_color": self.background_color,
            "duration_sec": self.duration_sec,
            "accent_color": self.accent_color,
        }


@dataclass(frozen=True)
class Storyboard:
    """Validated declarative specification for a rendered video."""

    title: str
    aspect_ratio: AspectRatio
    fps: int
    scenes: tuple[Scene, ...]

    @property
    def resolution(self) -> tuple[int, int]:
        return ASPECT_RATIO_RESOLUTIONS[self.aspect_ratio]

    @property
    def width(self) -> int:
        return self.resolution[0]

    @property
    def height(self) -> int:
        return self.resolution[1]

    @property
    def total_duration_sec(self) -> float:
        return round(sum(scene.duration_sec for scene in self.scenes), 6)

    @classmethod
    def from_dict(cls, data: Any) -> Storyboard:
        if not isinstance(data, dict):
            raise StoryboardValidationError("Storyboard root must be a JSON object.")

        title = _require_non_empty_str(data.get("title"), "title")

        aspect_ratio = data.get("aspect_ratio")
        if aspect_ratio not in ASPECT_RATIO_RESOLUTIONS:
            supported = ", ".join(sorted(ASPECT_RATIO_RESOLUTIONS.keys()))
            raise StoryboardValidationError(
                f"Field 'aspect_ratio' must be one of [{supported}], got {aspect_ratio!r}."
            )

        fps = _require_fps(data.get("fps"), "fps")

        raw_scenes = data.get("scenes")
        if not isinstance(raw_scenes, list) or not raw_scenes:
            raise StoryboardValidationError("Field 'scenes' must be a non-empty list.")

        scenes: list[Scene] = []
        seen_ids: set[str] = set()
        for idx, raw_scene in enumerate(raw_scenes):
            scene = Scene.from_dict(raw_scene, index=idx)
            if scene.id in seen_ids:
                raise StoryboardValidationError(f"Duplicate scene id detected: {scene.id!r}.")
            seen_ids.add(scene.id)
            scenes.append(scene)

        return cls(
            title=title,
            aspect_ratio=aspect_ratio,
            fps=fps,
            scenes=tuple(scenes),
        )

    @classmethod
    def from_json_file(cls, path: str | Path) -> Storyboard:
        storyboard_path = Path(path)
        if not storyboard_path.is_file():
            raise StoryboardValidationError(f"Storyboard file not found: {storyboard_path}")
        try:
            payload = json.loads(storyboard_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise StoryboardValidationError(
                f"Invalid JSON in storyboard {storyboard_path}: {exc}"
            ) from exc
        return cls.from_dict(payload)

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "aspect_ratio": self.aspect_ratio,
            "fps": self.fps,
            "scenes": [scene.to_dict() for scene in self.scenes],
        }


def load_storyboard(path: str | Path) -> Storyboard:
    """Load and validate a storyboard JSON file."""
    return Storyboard.from_json_file(path)
