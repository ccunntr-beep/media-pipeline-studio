"""Unit tests for storyboard models and schema validation."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from media_pipeline.models import Storyboard, StoryboardValidationError, load_storyboard


def _valid_payload(aspect_ratio: str = "9:16") -> dict[str, object]:
    return {
        "title": "Pipeline Architecture Overview",
        "aspect_ratio": aspect_ratio,
        "fps": 30,
        "scenes": [
            {
                "id": "intro",
                "narration": "First scene narration text.",
                "caption": "First scene caption.",
                "background_color": "#0f172a",
                "accent_color": "#38bdf8",
                "duration_sec": 2.5,
            },
            {
                "id": "outro",
                "narration": "Second scene narration text.",
                "caption": "Second scene caption.",
                "background_color": "#111827",
                "accent_color": "#34d399",
                "duration_sec": 1.5,
            },
        ],
    }


class TestStoryboardModels(unittest.TestCase):
    def test_valid_vertical_storyboard(self) -> None:
        sb = Storyboard.from_dict(_valid_payload("9:16"))
        self.assertEqual(sb.resolution, (1080, 1920))
        self.assertEqual(sb.width, 1080)
        self.assertEqual(sb.height, 1920)
        self.assertEqual(sb.total_duration_sec, 4.0)
        # Colors normalized to uppercase
        self.assertEqual(sb.scenes[0].background_color, "#0F172A")
        self.assertEqual(sb.scenes[0].accent_color, "#38BDF8")

    def test_valid_landscape_storyboard(self) -> None:
        sb = Storyboard.from_dict(_valid_payload("16:9"))
        self.assertEqual(sb.resolution, (1920, 1080))
        self.assertEqual(len(sb.scenes), 2)

    def test_round_trip_json_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "story.json"
            path.write_text(json.dumps(_valid_payload("16:9")), encoding="utf-8")
            loaded = load_storyboard(path)
            self.assertEqual(loaded.to_dict()["aspect_ratio"], "16:9")
            self.assertEqual(len(loaded.scenes), 2)

    def test_rejects_invalid_aspect_ratio(self) -> None:
        payload = _valid_payload("4:3")
        with self.assertRaises(StoryboardValidationError):
            Storyboard.from_dict(payload)

    def test_rejects_invalid_hex_color(self) -> None:
        payload = _valid_payload()
        payload["scenes"][0]["background_color"] = "blue"  # type: ignore[index]
        with self.assertRaises(StoryboardValidationError):
            Storyboard.from_dict(payload)

    def test_rejects_non_positive_duration(self) -> None:
        payload = _valid_payload()
        payload["scenes"][0]["duration_sec"] = 0  # type: ignore[index]
        with self.assertRaises(StoryboardValidationError):
            Storyboard.from_dict(payload)

    def test_rejects_boolean_fps(self) -> None:
        payload = _valid_payload()
        payload["fps"] = True
        with self.assertRaises(StoryboardValidationError):
            Storyboard.from_dict(payload)

    def test_rejects_duplicate_scene_ids(self) -> None:
        payload = _valid_payload()
        payload["scenes"][1]["id"] = "intro"  # type: ignore[index]
        with self.assertRaises(StoryboardValidationError):
            Storyboard.from_dict(payload)

    def test_rejects_empty_scenes(self) -> None:
        payload = _valid_payload()
        payload["scenes"] = []
        with self.assertRaises(StoryboardValidationError):
            Storyboard.from_dict(payload)


if __name__ == "__main__":
    unittest.main()
