# media-pipeline-studio

A declarative storyboard-to-video rendering pipeline built on the Python 3 standard library and FFmpeg.

Define a multi-scene script once in JSON and render broadcast-ready vertical (`9:16`, `1080x1920`) or landscape (`16:9`, `1920x1080`) MP4 videos with synchronized voice tracks, timeline-aligned SRT/ASS subtitles, EBU R128 loudness normalization, and automated `ffprobe` stream verification — with **zero third-party Python dependencies**.

---

## Architecture

```mermaid
flowchart LR
    A["Storyboard JSON"] --> B["Schema Validator<br/>(models.py)"]
    B --> C["TTS Provider<br/>(SynthTone / HttpTTS)"]
    B --> D["Subtitle Engine<br/>(SRT + Styled ASS)"]
    C --> E["Scene WAV Tracks"]
    D --> F["Aligned .srt & .ass"]
    B --> G["FFmpeg Filtergraph Builder<br/>(renderer.py)"]
    E --> G
    F --> G
    G --> H["H.264 + AAC MP4<br/>(yuv420p, +faststart, loudnorm)"]
    H --> I["ffprobe Verification<br/>(Codec, Resolution, Streams)"]
```

### Design Highlights

- **Zero-dependency Python core**: Pure Python 3.10+ stdlib (`dataclasses`, `wave`, `math`, `urllib`, `subprocess`, `json`) plus system `ffmpeg` / `ffprobe`.
- **Capability-aware FFmpeg assembly**: Inspects `ffmpeg -filters` at runtime before building the filtergraph:
  - Uses `color`, `drawbox`, `fade`, and (when `libfreetype` + a system font are available) `drawtext` for scene card composition.
  - Burns styled `.ass` subtitles directly onto video when `libass` (`ass` filter) is compiled in; automatically falls back to embedding `.srt` as an MP4 `mov_text` subtitle stream while always writing sidecar `.srt` and `.ass` files.
  - Applies EBU R128 loudness normalization (`loudnorm=I=-16:TP=-1.5:LRA=11`) with a safe `volume` fallback.
- **Deterministic offline verification**: `SynthToneTTSProvider` synthesizes valid 16-bit PCM WAV tracks matching scene durations so unit tests, end-to-end FFmpeg renders, and CI pipelines run with zero API keys.
- **Strict post-render verification**: Every render is verified via `ffprobe` for non-zero output size, `h264`/`aac` codecs, `yuv420p` pixel format, and exact target resolution.

---

## Requirements

- Python **3.10+**
- `ffmpeg` and `ffprobe` on `PATH` (or `/opt/homebrew/bin` on macOS)

---

## Quickstart

### 1. Validate a Storyboard

```bash
PYTHONPATH=src python3 -m media_pipeline.cli validate \
  --storyboard examples/demo_vertical.json
```

### 2. Render to MP4 (Offline Deterministic Audio)

```bash
PYTHONPATH=src python3 -m media_pipeline.cli render \
  --storyboard examples/demo_vertical.json \
  --out build/demo.mp4
```

This writes:
- `build/demo.mp4` — H.264 / AAC (`yuv420p`, `+faststart`) verified by `ffprobe`
- `build/demo.srt` — SubRip timeline captions
- `build/demo.ass` — Styled Advanced SubStation Alpha captions scaled to the storyboard resolution

Pass `--json-report` to print machine-readable `ffprobe` metadata and artifact paths to stdout.

### 3. Generate Subtitles Only

```bash
PYTHONPATH=src python3 -m media_pipeline.cli subtitles \
  --storyboard examples/demo_vertical.json \
  --out-dir build/captions
```

### Optional Editable Install

```bash
python3 -m pip install --no-build-isolation --no-deps -e .
media-pipeline render --storyboard examples/demo_vertical.json --out build/demo.mp4
```

---

## Storyboard Schema

```json
{
  "title": "Declarative Media Pipelines",
  "aspect_ratio": "9:16",
  "fps": 30,
  "scenes": [
    {
      "id": "hook",
      "narration": "Stop hand-editing timelines in GUI tools when your video format is repeatable.",
      "caption": "Treat video assembly like a deterministic build pipeline.",
      "background_color": "#0F172A",
      "accent_color": "#38BDF8",
      "duration_sec": 3.0
    }
  ]
}
```

| Field | Type | Constraints |
| --- | --- | --- |
| `title` | `string` | Non-empty storyboard title |
| `aspect_ratio` | `"9:16" \| "16:9"` | Maps to `1080x1920` or `1920x1080` |
| `fps` | `integer` | `1..120` |
| `scenes[].id` | `string` | Unique identifier matching `^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$` |
| `scenes[].narration` | `string` | Spoken text passed to the configured `TTSProvider` |
| `scenes[].caption` | `string` | On-screen subtitle text (auto word-wrapped and split across sub-cues if long) |
| `scenes[].background_color` | `string` | 6-digit hex color (`#RRGGBB`) |
| `scenes[].accent_color` | `string` | 6-digit hex color (`#RRGGBB`) |
| `scenes[].duration_sec` | `number` | `(0, 600]` seconds (expanded automatically if neural TTS audio is longer) |

---

## Extending with Neural TTS APIs

`HttpTTSProvider` reads credentials strictly from environment variables and never stores secrets in storyboards or code.

### CLI Usage

```bash
export TTS_API_KEY="your-api-key"

PYTHONPATH=src python3 -m media_pipeline.cli render \
  --storyboard examples/demo_vertical.json \
  --out build/demo_neural.mp4 \
  --tts http \
  --tts-endpoint "https://api.your-tts-provider.example/v1/audio/speech" \
  --tts-api-key-env TTS_API_KEY \
  --tts-model "neural-tts-1" \
  --tts-voice "alloy"
```

### Custom Provider Adapter in Python

```python
from pathlib import Path
from media_pipeline import HttpTTSProvider, MediaRenderer, load_storyboard

tts = HttpTTSProvider(
    endpoint_url="https://api.your-tts-provider.example/v1/speech",
    api_key_env="MY_TTS_API_KEY",
    model="studio-v2",
    voice="narrator-en",
    payload_builder=lambda text, model, voice: {
        "model_id": model,
        "voice_id": voice,
        "text": text,
        "output_format": "pcm_48000",
    },
)

storyboard = load_storyboard("examples/demo_vertical.json")
result = MediaRenderer(tts_provider=tts).render(storyboard, Path("build/out.mp4"))
print(result.probe.to_dict())
```

---

## Testing

Run the complete `unittest` suite (schema validation, SRT/ASS alignment, PCM WAV synthesis, mocked HTTP TTS, and live end-to-end FFmpeg + `ffprobe` verification):

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

---

## Project Layout

```text
media-pipeline-studio/
├── .github/workflows/ci.yml
├── examples/
│   └── demo_vertical.json
├── src/media_pipeline/
│   ├── __init__.py
│   ├── __main__.py
│   ├── cli.py
│   ├── models.py
│   ├── renderer.py
│   ├── subtitles.py
│   └── tts.py
├── tests/
│   ├── test_models.py
│   ├── test_renderer_e2e.py
│   ├── test_subtitles.py
│   └── test_tts.py
├── LICENSE
├── pyproject.toml
└── README.md
```

## License

MIT License — see [LICENSE](LICENSE).
