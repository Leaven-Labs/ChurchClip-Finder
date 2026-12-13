"""The ``churchclips`` command line."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Literal

import typer

from churchclips import __version__
from churchclips.core.settings import Settings, SettingsError, load_settings

app = typer.Typer(
    help="ChurchClips Finder: finds short clips in a church's weekly sermon video.",
    no_args_is_help=True,
    add_completion=False,
)


def _settings(ctx: typer.Context) -> Settings:
    return ctx.obj


def _not_yet(milestone: str) -> None:
    typer.echo(f"Not implemented yet (ROADMAP milestone {milestone}).", err=True)
    raise typer.Exit(code=1)


def _version(value: bool) -> None:
    if value:
        typer.echo(__version__)
        raise typer.Exit()


@app.callback()
def main(
    ctx: typer.Context,
    config: Annotated[
        Path | None,
        typer.Option(
            "--config",
            "-c",
            help="TOML config file. Default: $CHURCHCLIPS_CONFIG, then ./churchclips.toml.",
            dir_okay=False,
        ),
    ] = None,
    version: Annotated[
        bool,
        typer.Option("--version", callback=_version, is_eager=True, help="Show the version."),
    ] = False,
) -> None:
    try:
        ctx.obj = load_settings(config)
    except SettingsError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=2) from exc


@app.command()
def transcribe(
    ctx: typer.Context,
    video: Annotated[Path, typer.Argument(help="Sermon video file.")],
    force: Annotated[
        bool, typer.Option("--force", help="Transcribe again even if this file is cached.")
    ] = False,
) -> None:
    """Transcribe a sermon video with word timings and store its sentences."""
    from churchclips.core.log import setup_logging
    from churchclips.ingest import AudioError
    from churchclips.segment import format_timecode
    from churchclips.transcribe import TranscriptionError
    from churchclips.transcribe.pipeline import transcribe_video

    setup_logging()
    try:
        summary = transcribe_video(_settings(ctx), video, force=force)
    except (TranscriptionError, AudioError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc

    status = "cached, not transcribed again" if summary.cached else "transcribed"
    duration = format_timecode(summary.duration_seconds) if summary.duration_seconds else "unknown"
    typer.echo(f"Sermon {summary.sermon_id}: {summary.title} ({status})")
    typer.echo(f"  length      {duration}")
    typer.echo(f"  engine      {summary.engine} {summary.model}")
    typer.echo(f"  words       {summary.words}")
    typer.echo(f"  sentences   {summary.sentences} (longest {summary.longest_sentence:.1f} s)")
    typer.echo(f"  took        {summary.transcribe_seconds:.0f} s to transcribe")


@app.command()
def find(
    target: Annotated[str, typer.Argument(help="Sermon video or sermon id.")],
    provider: Annotated[
        Literal["anthropic", "openai_compatible"] | None,
        typer.Option(help="LLM provider. Default: from config."),
    ] = None,
    model: Annotated[str | None, typer.Option(help="Model name. Default: from config.")] = None,
) -> None:
    """Find candidate clips in a transcribed sermon."""
    _not_yet("M3")


@app.command("eval")
def eval_(
    golden_dir: Annotated[Path, typer.Argument(help="Folder of golden-set YAML files.")],
) -> None:
    """Score the finder against the golden set."""
    _not_yet("M2")


@app.command()
def serve(
    ctx: typer.Context,
    host: Annotated[str | None, typer.Option(help="Default: from config (127.0.0.1).")] = None,
    port: Annotated[int | None, typer.Option(help="Default: from config (8000).")] = None,
) -> None:
    """Start the review page."""
    import uvicorn

    from churchclips.core.database import upgrade_database
    from churchclips.web.app import create_app

    settings = _settings(ctx)
    upgrade_database(settings)
    uvicorn.run(
        create_app(settings),
        host=host or settings.web.host,
        port=port or settings.web.port,
    )


if __name__ == "__main__":
    app()
