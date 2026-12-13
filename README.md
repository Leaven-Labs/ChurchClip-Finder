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
uv run churchclips serve                            # http://127.0.0.1:8000
uv run pytest
uv run ruff check .
```

The Anthropic key is read from the `ANTHROPIC_API_KEY` environment variable,
never from the config file.

Status: Session 0 scaffold. `transcribe`, `find` and `eval` are placeholders
until milestones M1–M3.
