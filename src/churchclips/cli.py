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
    typer.echo(f"  hash        {summary.file_hash[:12]}")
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
    ctx: typer.Context,
    golden_dir: Annotated[Path, typer.Argument(help="Folder of golden-set YAML files.")],
    finder: Annotated[
        Literal["baseline"], typer.Option(help="Finder to score. M3 adds the LLM finder.")
    ] = "baseline",
    shown: Annotated[
        int | None,
        typer.Option(min=1, help="Candidates shown per sermon. Default: from config (8)."),
    ] = None,
) -> None:
    """Score a finder against the golden set and write a markdown report."""
    from churchclips.eval import BaselineFinder, GoldenError
    from churchclips.eval.report import summary_rows
    from churchclips.eval.runner import run_eval

    settings = _settings(ctx)
    k = shown or settings.finder.candidates_shown
    chosen = BaselineFinder(settings.clips.target_seconds, settings.clips.max_seconds)
    try:
        outcome = run_eval(settings, golden_dir, chosen, shown=k)
    except GoldenError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc

    for s in outcome.sermons:
        if s.skipped:
            typer.echo(f"Skipped {s.id}: {s.skipped}", err=True)
    if not outcome.scored:
        typer.echo("No golden sermon could be scored.", err=True)
        raise typer.Exit(code=1)
    typer.echo(f"{finder}: found@{k}")
    for sermon, total, found_count, rate in summary_rows(outcome):
        typer.echo(f"  {sermon:<24} {found_count:>3} of {total:<3} {rate:>5}")
    typer.echo(f"Run {outcome.run_id}. Report: {outcome.report_path}")


@app.command()
def sentences(
    ctx: typer.Context,
    sermon: Annotated[str, typer.Argument(help="Sermon video, or its hash (12+ characters).")],
) -> None:
    """Print a transcribed sermon as numbered, timecoded sentences."""
    from churchclips.core.database import make_engine, make_session_factory, upgrade_database
    from churchclips.core.sermons import SermonNotFound, find_sermon
    from churchclips.eval.runner import sentences_of
    from churchclips.segment import format_timecode

    settings = _settings(ctx)
    upgrade_database(settings)
    engine = make_engine(settings)
    try:
        with make_session_factory(engine)() as session:
            try:
                found = find_sermon(session, sermon)
            except SermonNotFound as exc:
                typer.echo(str(exc), err=True)
                raise typer.Exit(code=1) from exc
            rows = sentences_of(found)
            typer.echo(f"# {found.title} ({found.file_hash[:12]})")
            for s in rows:
                typer.echo(
                    f"{s.index:4d}  {format_timecode(s.start)} - {format_timecode(s.end)}  {s.text}"
                )
    finally:
        engine.dispose()


golden_app = typer.Typer(help="Golden-set files: the clips a person would have picked.")
app.add_typer(golden_app, name="golden")


@golden_app.command("new")
def golden_new(
    ctx: typer.Context,
    sermon: Annotated[str, typer.Argument(help="Sermon video, or its hash (12+ characters).")],
    sermon_id: Annotated[
        str, typer.Option("--id", help="Neutral id and file name, e.g. the date: 2026-11-29.")
    ],
    folder: Annotated[Path, typer.Option("--dir", help="Golden-set folder.")] = Path("golden"),
) -> None:
    """Write a golden-file skeleton for a transcribed sermon."""
    import re

    from churchclips.core.database import make_engine, make_session_factory, upgrade_database
    from churchclips.core.sermons import SermonNotFound, find_sermon
    from churchclips.eval.golden import golden_skeleton

    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}", sermon_id):
        typer.echo("--id may use letters, digits, '.', '_' and '-' only.", err=True)
        raise typer.Exit(code=2)
    target = folder / f"{sermon_id}.yaml"
    if target.exists():
        typer.echo(f"{target} already exists; not overwriting it.", err=True)
        raise typer.Exit(code=1)

    settings = _settings(ctx)
    upgrade_database(settings)
    engine = make_engine(settings)
    try:
        with make_session_factory(engine)() as session:
            try:
                file_hash = find_sermon(session, sermon).file_hash
            except SermonNotFound as exc:
                typer.echo(str(exc), err=True)
                raise typer.Exit(code=1) from exc
    finally:
        engine.dispose()
    folder.mkdir(parents=True, exist_ok=True)
    target.write_text(golden_skeleton(sermon_id, file_hash), encoding="utf-8")
    typer.echo(f"Wrote {target}. Add the clips you would pick; see golden/README.md.")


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
