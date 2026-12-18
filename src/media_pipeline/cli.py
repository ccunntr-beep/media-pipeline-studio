"""Command-line interface for media-pipeline-studio."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from media_pipeline.models import StoryboardValidationError, load_storyboard
from media_pipeline.renderer import MediaRenderer, RenderConfig, RenderError
from media_pipeline.subtitles import build_timeline_cues, generate_ass, generate_srt
from media_pipeline.tts import HttpTTSProvider, SynthToneTTSProvider, TTSError, TTSProvider


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="media-pipeline",
        description="Declarative storyboard-to-video rendering pipeline powered by Python and FFmpeg.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    # render
    render_p = subparsers.add_parser("render", help="Render a storyboard JSON file to an MP4 video.")
    render_p.add_argument(
        "--storyboard",
        required=True,
        help="Path to the storyboard JSON specification.",
    )
    render_p.add_argument(
        "--out",
        required=True,
        help="Destination path for the rendered MP4 file.",
    )
    render_p.add_argument(
        "--tts",
        choices=("synth", "http"),
        default="synth",
        help="Voice synthesis backend ('synth' for offline deterministic WAV, 'http' for neural API).",
    )
    render_p.add_argument(
        "--tts-endpoint",
        default=None,
        help="HTTP endpoint URL when --tts=http.",
    )
    render_p.add_argument(
        "--tts-api-key-env",
        default="TTS_API_KEY",
        help="Environment variable holding the neural TTS API key when --tts=http.",
    )
    render_p.add_argument(
        "--tts-model",
        default="neural-tts-1",
        help="Model identifier sent to the neural TTS endpoint.",
    )
    render_p.add_argument(
        "--tts-voice",
        default="alloy",
        help="Voice identifier sent to the neural TTS endpoint.",
    )
    render_p.add_argument(
        "--subtitle-mode",
        choices=("auto", "burn", "embed", "none"),
        default="auto",
        help="Subtitle rendering strategy (default: auto).",
    )
    render_p.add_argument(
        "--preset",
        default="veryfast",
        help="x264 encoding preset (default: veryfast).",
    )
    render_p.add_argument(
        "--no-loudnorm",
        action="store_true",
        help="Disable EBU R128 loudness normalization.",
    )
    render_p.add_argument(
        "--keep-workdir",
        action="store_true",
        help="Preserve intermediate per-scene WAV tracks alongside the output.",
    )
    render_p.add_argument(
        "--json-report",
        action="store_true",
        help="Print structured JSON render metadata to stdout.",
    )

    # validate
    validate_p = subparsers.add_parser("validate", help="Validate a storyboard JSON file.")
    validate_p.add_argument(
        "--storyboard",
        required=True,
        help="Path to the storyboard JSON specification.",
    )

    # subtitles
    sub_p = subparsers.add_parser(
        "subtitles", help="Generate aligned SRT and styled ASS subtitle files without video rendering."
    )
    sub_p.add_argument(
        "--storyboard",
        required=True,
        help="Path to the storyboard JSON specification.",
    )
    sub_p.add_argument(
        "--out-dir",
        required=True,
        help="Directory where .srt and .ass files will be written.",
    )

    return parser


def _resolve_tts_provider(args: argparse.Namespace) -> TTSProvider:
    if args.tts == "synth":
        return SynthToneTTSProvider()
    if not args.tts_endpoint:
        raise TTSError("--tts-endpoint is required when using --tts=http.")
    return HttpTTSProvider(
        endpoint_url=args.tts_endpoint,
        api_key_env=args.tts_api_key_env,
        model=args.tts_model,
        voice=args.tts_voice,
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        storyboard = load_storyboard(args.storyboard)

        if args.command == "validate":
            summary = {
                "status": "valid",
                "title": storyboard.title,
                "aspect_ratio": storyboard.aspect_ratio,
                "resolution": f"{storyboard.width}x{storyboard.height}",
                "fps": storyboard.fps,
                "scene_count": len(storyboard.scenes),
                "total_duration_sec": storyboard.total_duration_sec,
            }
            print(json.dumps(summary, indent=2))
            return 0

        if args.command == "subtitles":
            out_dir = Path(args.out_dir)
            out_dir.mkdir(parents=True, exist_ok=True)
            stem = Path(args.storyboard).stem
            cues = build_timeline_cues(storyboard)
            srt_file = out_dir / f"{stem}.srt"
            ass_file = out_dir / f"{stem}.ass"
            srt_file.write_text(generate_srt(cues), encoding="utf-8")
            ass_file.write_text(generate_ass(storyboard, cues), encoding="utf-8")
            print(f"Generated {len(cues)} cues -> {srt_file} and {ass_file}")
            return 0

        if args.command == "render":
            provider = _resolve_tts_provider(args)
            config = RenderConfig(
                video_preset=args.preset,
                normalize_loudness=not args.no_loudnorm,
                subtitle_mode=args.subtitle_mode,
                keep_workdir=args.keep_workdir,
            )
            renderer = MediaRenderer(tts_provider=provider, config=config)
            result = renderer.render(storyboard, args.out)

            if args.json_report:
                print(json.dumps(result.to_dict(), indent=2))
            else:
                probe = result.probe
                print(
                    f"Rendered {result.output_path} "
                    f"({probe.width}x{probe.height}, {probe.duration_sec:.2f}s, "
                    f"{probe.video_codec}/{probe.audio_codec}, "
                    f"subtitles={result.subtitle_mode}, "
                    f"loudnorm={result.loudness_normalized}, "
                    f"{probe.file_size_bytes:,} bytes)"
                )
            return 0

        parser.error(f"Unknown command: {args.command}")
        return 2
    except (StoryboardValidationError, TTSError, RenderError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
