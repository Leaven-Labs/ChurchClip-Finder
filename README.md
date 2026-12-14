# ChurchClips Finder

Finds short, self-contained clips in a church's weekly sermon video, for a person to review and pick. Part of Leaven Labs. MIT licensed.

See [ROADMAP.md](ROADMAP.md) for the plan and [CLAUDE.md](CLAUDE.md) for the working rules.

## Getting started

Built for an Apple Silicon Mac first; Windows is supported too. Needs
[uv](https://docs.astral.sh/uv/) and, from milestone M1, ffmpeg. On a Mac:
`brew install uv ffmpeg`.

```
uv sync
uv run pre-commit install
cp churchclips.example.toml churchclips.toml       # Windows: copy; then edit
uv run churchclips --help
uv run churchclips transcribe "path/to/sermon.mp4"  # word-timed transcript + sentences
uv run churchclips serve                            # http://127.0.0.1:8000
uv run pytest
uv run ruff check .
```

The Anthropic key is read from the `ANTHROPIC_API_KEY` environment variable,
never from the config file.

## Transcribing

`churchclips transcribe` extracts the audio with ffmpeg, transcribes it with
faster-whisper (large-v3-turbo, CPU int8, beam size 5, music and silence
trimmed from the ends by voice-activity detection) and
stores the words and numbered sentences in SQLite under `data/`. A file is
cached by its SHA-256, so the same video is never transcribed twice (`--force`
does it again). The first run downloads the Whisper model (about 1.6 GB).

Settings live under `[transcribe]` in the config file: put the pastor's name,
the church name, local places and often-misheard biblical names in
`vocabulary`. On an Apple Silicon Mac, `device = "mps"` uses the GPU through
CTranslate2's experimental backend, and `provider = "mlx_whisper"` uses
mlx-whisper after `uv sync --extra mlx`. Neither is the default: see
`spikes/finder/FINDINGS.md`.

## Measuring

`churchclips eval golden/` scores a finder against the hand-picked clips in
`golden/` (found@8, misses, surprises) and writes a report under `data/reports/`.
Until M3 the only finder is the baseline: evenly spread ~30-second windows. See
[golden/README.md](golden/README.md) for marking clips.

Status: M1 (transcripts) and M2 (golden set and evaluation) done. `find` is a
placeholder until milestone M3.
