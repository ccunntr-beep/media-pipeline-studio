"""Unit tests for SRT and ASS subtitle generation and timeline alignment."""

from __future__ import annotations

import unittest

from media_pipeline.models import Storyboard
from media_pipeline.subtitles import (
    build_timeline_cues,
    format_ass_timestamp,
    format_srt_timestamp,
    generate_ass,
    generate_srt,
    hex_to_ass_bgr,
    wrap_caption,
)


class TestSubtitles(unittest.TestCase):
    def setUp(self) -> None:
        self.storyboard = Storyboard.from_dict(
            {
                "title": "Subtitle Timing Verification",
                "aspect_ratio": "9:16",
                "fps": 30,
                "scenes": [
                    {
                        "id": "s1",
                        "narration": "Scene one narration.",
                        "caption": "Declarative storyboards keep video builds reproducible.",
                        "background_color": "#0F172A",
                        "accent_color": "#38BDF8",
                        "duration_sec": 2.5,
                    },
                    {
                        "id": "s2",
                        "narration": "Scene two narration.",
                        "caption": "Every cue aligns cleanly across scene boundaries.",
                        "background_color": "#111827",
                        "accent_color": "#34D399",
                        "duration_sec": 3.25,
                    },
                ],
            }
        )

    def test_timestamp_formatting(self) -> None:
        self.assertEqual(format_srt_timestamp(0.0), "00:00:00,000")
        self.assertEqual(format_srt_timestamp(65.432), "00:01:05,432")
        self.assertEqual(format_ass_timestamp(0.0), "0:00:00.00")
        self.assertEqual(format_ass_timestamp(65.432), "0:01:05.43")

    def test_hex_to_ass_bgr_conversion(self) -> None:
        self.assertEqual(hex_to_ass_bgr("#38BDF8"), "&H00F8BD38")
        self.assertEqual(hex_to_ass_bgr("#FF0000", alpha=0x80), "&H800000FF")

    def test_word_wrapping(self) -> None:
        lines = wrap_caption(
            "Declarative storyboards keep video builds reproducible.",
            max_chars_per_line=22,
        )
        self.assertGreaterEqual(len(lines), 2)
        for line in lines:
            self.assertLessEqual(len(line), 22)

    def test_timeline_cue_alignment_and_serialization(self) -> None:
        cues = build_timeline_cues(self.storyboard, max_chars_per_line=30, max_lines_per_cue=2)
        self.assertEqual(len(cues), 2)
        self.assertAlmostEqual(cues[0].start_sec, 0.0)
        self.assertAlmostEqual(cues[0].end_sec, 2.5)
        self.assertAlmostEqual(cues[1].start_sec, 2.5)
        self.assertAlmostEqual(cues[1].end_sec, 5.75)

        srt = generate_srt(cues)
        self.assertIn("00:00:00,000 --> 00:00:02,500", srt)
        self.assertIn("00:00:02,500 --> 00:00:05,750", srt)

        ass = generate_ass(self.storyboard, cues)
        self.assertIn("PlayResX: 1080", ass)
        self.assertIn("PlayResY: 1920", ass)
        self.assertIn("Dialogue: 0,0:00:00.00,0:00:02.50,Default,s1", ass)
        self.assertIn("Dialogue: 0,0:00:02.50,0:00:05.75,Default,s2", ass)

    def test_long_caption_splits_proportionally_across_sub_cues(self) -> None:
        long_sb = Storyboard.from_dict(
            {
                "title": "Long Caption Split",
                "aspect_ratio": "9:16",
                "fps": 30,
                "scenes": [
                    {
                        "id": "dense",
                        "narration": "Dense narration.",
                        "caption": (
                            "One two three four five six seven eight nine ten eleven "
                            "twelve thirteen fourteen fifteen sixteen seventeen eighteen."
                        ),
                        "background_color": "#0F172A",
                        "accent_color": "#38BDF8",
                        "duration_sec": 6.0,
                    }
                ],
            }
        )
        cues = build_timeline_cues(long_sb, max_chars_per_line=22, max_lines_per_cue=2)
        self.assertGreaterEqual(len(cues), 2)
        self.assertAlmostEqual(cues[0].start_sec, 0.0)
        self.assertAlmostEqual(cues[-1].end_sec, 6.0)
        for prev, nxt in zip(cues, cues[1:]):
            self.assertAlmostEqual(prev.end_sec, nxt.start_sec, places=5)


if __name__ == "__main__":
    unittest.main()
