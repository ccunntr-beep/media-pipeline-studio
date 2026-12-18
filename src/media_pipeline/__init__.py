"""Declarative storyboard-to-video rendering pipeline."""

from media_pipeline.models import (
    ASPECT_RATIO_RESOLUTIONS,
    Scene,
    Storyboard,
    StoryboardValidationError,
    load_storyboard,
)
from media_pipeline.renderer import (
    FFmpegCapabilities,
    MediaRenderer,
    ProbeMetadata,
    RenderConfig,
    RenderError,
    RenderResult,
    probe_media,
)
from media_pipeline.subtitles import (
    SubtitleCue,
    build_timeline_cues,
    generate_ass,
    generate_srt,
    wrap_caption,
)
from media_pipeline.tts import (
    AudioAsset,
    HttpTTSProvider,
    SynthToneTTSProvider,
    TTSError,
    TTSProvider,
)

__all__ = [
    "ASPECT_RATIO_RESOLUTIONS",
    "AudioAsset",
    "FFmpegCapabilities",
    "HttpTTSProvider",
    "MediaRenderer",
    "ProbeMetadata",
    "RenderConfig",
    "RenderError",
    "RenderResult",
    "Scene",
    "Storyboard",
    "StoryboardValidationError",
    "SubtitleCue",
    "SynthToneTTSProvider",
    "TTSError",
    "TTSProvider",
    "build_timeline_cues",
    "generate_ass",
    "generate_srt",
    "load_storyboard",
    "probe_media",
    "wrap_caption",
]

__version__ = "0.1.0"
