"""End-to-end FFmpeg rendering and ffprobe verification tests."""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from media_pipeline.cli import main as cli_main
from media_pipeline.models import Storyboard, load_storyboard
from media_pipeline.renderer import MediaRenderer, RenderConfig, probe_media

REPO_ROOT = Path(__file__).resolve().parent.parent
DEMO_STORYBOARD = REPO_ROOT / "examples" / "demo_vertical.json"


class TestRendererEndToEnd(unittest.TestCase):
    def test_render_demo_vertical_and_verify_with_ffprobe(self) -> None:
        storyboard = load_storyboard(DEMO_STORYBOARD)
        renderer = MediaRenderer(config=RenderConfig(video_preset="ultrafast"))

        with tempfile.TemporaryDirectory() as tmpdir:
            out_mp4 = Path(tmpdir) / "demo_vertical.mp4"
            result = renderer.render(storyboard, out_mp4)

            # Verify output files exist and are non-empty
            self.assertTrue(result.output_path.is_file())
            self.assertGreater(result.output_path.stat().st_size, 10_000)
            self.assertTrue(result.srt_path.is_file())
            self.assertTrue(result.ass_path.is_file())
            self.assertIn("PlayResX: 1080", result.ass_path.read_text(encoding="utf-8"))

            # Independent ffprobe verification
            probed = probe_media(out_mp4)
            self.assertEqual(probed.width, 1080)
            self.assertEqual(probed.height, 1920)
            self.assertEqual(probed.video_codec, "h264")
            self.assertEqual(probed.audio_codec, "aac")
            self.assertEqual(probed.pixel_format, "yuv420p")
            self.assertAlmostEqual(probed.duration_sec, storyboard.total_duration_sec, delta=0.5)

            if result.subtitle_mode == "embedded_mov_text":
                self.assertIn("mov_text", probed.subtitle_codecs)

    def test_render_landscape_16_9_and_verify_resolution(self) -> None:
        storyboard = Storyboard.from_dict(
            {
                "title": "Landscape Render Verification",
                "aspect_ratio": "16:9",
                "fps": 24,
                "scenes": [
                    {
                        "id": "wide_1",
                        "narration": "Landscape scene one.",
                        "caption": "16:9 widescreen rendering verified end to end.",
                        "background_color": "#0B1120",
                        "accent_color": "#38BDF8",
                        "duration_sec": 1.2,
                    },
                    {
                        "id": "wide_2",
                        "narration": "Landscape scene two.",
                        "caption": "Synchronized AAC audio with loudness normalization.",
                        "background_color": "#1E293B",
                        "accent_color": "#F59E0B",
                        "duration_sec": 1.2,
                    },
                ],
            }
        )
        renderer = MediaRenderer(config=RenderConfig(video_preset="ultrafast"))

        with tempfile.TemporaryDirectory() as tmpdir:
            out_mp4 = Path(tmpdir) / "landscape.mp4"
            renderer.render(storyboard, out_mp4)

            probed = probe_media(out_mp4)
            self.assertEqual((probed.width, probed.height), (1920, 1080))
            self.assertEqual(probed.video_codec, "h264")
            self.assertEqual(probed.audio_codec, "aac")
            self.assertAlmostEqual(probed.duration_sec, 2.4, delta=0.5)

    def test_cli_validate_and_render_smoke(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            sb_path = Path(tmpdir) / "short.json"
            sb_path.write_text(
                json.dumps(
                    {
                        "title": "CLI Smoke Test",
                        "aspect_ratio": "9:16",
                        "fps": 30,
                        "scenes": [
                            {
                                "id": "s1",
                                "narration": "Quick CLI smoke render.",
                                "caption": "CLI smoke test passed.",
                                "background_color": "#0F172A",
                                "accent_color": "#38BDF8",
                                "duration_sec": 1.0,
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            out_mp4 = Path(tmpdir) / "cli_out.mp4"

            stdout_buf = io.StringIO()
            with contextlib.redirect_stdout(stdout_buf):
                rc_val = cli_main(["validate", "--storyboard", str(sb_path)])
            self.assertEqual(rc_val, 0)
            self.assertIn('"status": "valid"', stdout_buf.getvalue())

            render_buf = io.StringIO()
            with contextlib.redirect_stdout(render_buf):
                rc_render = cli_main(
                    [
                        "render",
                        "--storyboard",
                        str(sb_path),
                        "--out",
                        str(out_mp4),
                        "--preset",
                        "ultrafast",
                    ]
                )
            self.assertEqual(rc_render, 0)
            self.assertIn("1080x1920", render_buf.getvalue())
            probed = probe_media(out_mp4)
            self.assertEqual((probed.width, probed.height), (1080, 1920))


if __name__ == "__main__":
    unittest.main()
