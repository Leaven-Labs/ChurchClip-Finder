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


def _close(provider: object) -> None:
    """Stop anything a provider started (the built-in model's server)."""
    close = getattr(provider, "close", None)
    if callable(close):
        close()


PROMPT_HELP = "Use another prompt version for this run, e.g. candidates=v2 (repeatable)."


def _parse_prompts(values: list[str] | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for value in values or []:
        name, _, version = value.partition("=")
        if not name.strip() or not version.strip():
            typer.echo(
                f"--prompt takes NAME=VERSION, e.g. candidates=v2 (got {value!r}).", err=True
            )
            raise typer.Exit(code=2)
        out[name.strip()] = version.strip()
    return out


def _llm_finder(  # type: ignore[no-untyped-def]
    settings: Settings,
    provider: str | None,
    model: str | None,
    prompts: dict[str, str] | None = None,
    llm=None,
):
    from churchclips.finder.llm_finder import LLMFinder
    from churchclips.finder.prompts import PromptError
    from churchclips.llm import LLMError, get_provider

    try:
        return LLMFinder(settings, llm or get_provider(settings, provider, model), prompts)
    except PromptError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=2) from exc
    except LLMError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc


@app.command()
def find(
    ctx: typer.Context,
    target: Annotated[str, typer.Argument(help="Sermon video, or its hash (12+ characters).")],
    provider: Annotated[
        Literal["anthropic", "openai_compatible", "builtin"] | None,
        typer.Option(help="LLM provider. Default: from config."),
    ] = None,
    model: Annotated[str | None, typer.Option(help="Model name. Default: from config.")] = None,
    prompt: Annotated[list[str] | None, typer.Option("--prompt", help=PROMPT_HELP)] = None,
) -> None:
    """Find candidate clips in a sermon (transcribing it first if needed)."""
    from churchclips.core.database import make_engine, make_session_factory, upgrade_database
    from churchclips.core.log import setup_logging
    from churchclips.core.sermons import SermonNotFound, find_sermon
    from churchclips.finder.service import run_and_store
    from churchclips.ingest import AudioError
    from churchclips.llm import LLMError
    from churchclips.segment import format_timecode
    from churchclips.transcribe import TranscriptionError
    from churchclips.transcribe.pipeline import transcribe_video

    setup_logging()
    settings = _settings(ctx)
    finder = _llm_finder(settings, provider, model, _parse_prompts(prompt))
    video = Path(target).expanduser()
    if video.is_file():
        try:
            transcribe_video(settings, video)  # cached when already transcribed
        except (TranscriptionError, AudioError) as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(code=1) from exc
    upgrade_database(settings)
    engine = make_engine(settings)
    try:
        with make_session_factory(engine)() as session:
            try:
                sermon = find_sermon(session, target)
            except SermonNotFound as exc:
                typer.echo(str(exc), err=True)
                raise typer.Exit(code=1) from exc
            if not sermon.transcripts:
                typer.echo("That sermon has no transcript yet.", err=True)
                raise typer.Exit(code=1)
            try:
                stored = run_and_store(
                    session, finder, sermon, shown=settings.finder.candidates_shown
                )
            except LLMError as exc:
                typer.echo(str(exc), err=True)
                raise typer.Exit(code=1) from exc
    finally:
        engine.dispose()
        _close(finder.provider)

    if stored.finder_run is None:
        typer.echo(f"Run {stored.run_id} failed: {stored.error}", err=True)
        raise typer.Exit(code=1)
    run = stored.finder_run
    typer.echo(f"Run {stored.run_id}: {sermon.title} ({run.provider} {run.model})")
    if run.sermon_map:
        typer.echo(f"Big idea: {run.sermon_map.big_idea}")
    typer.echo("")
    for item in sorted((a for a in run.assessed if a.rank), key=lambda a: a.rank or 0):
        p, c = item.proposal, item.cold_read
        assert item.cut_start is not None and item.cut_end is not None and c is not None
        typer.echo(
            f"{item.rank}. {format_timecode(item.cut_start)} - {format_timecode(item.cut_end)}"
            f" ({item.length:.1f} s)  {p.kind}  {p.title}"
        )
        typer.echo(
            f"   standalone {c.standalone}, hook {c.hook}, payoff {c.payoff}"
            f" (score {item.score:g}); sentences {p.start}-{p.end}"
        )
        typer.echo(f"   Why: {p.why}")
        for flag in item.flags:
            typer.echo(f"   Flag: {flag}")
    rejected = sum(1 for a in run.assessed if a.rejected)
    dropped = sum(1 for a in run.assessed if a.dropped and not a.rank)
    u = run.usage
    cost = f"${run.cost:.3f}" if run.cost is not None else "cost unknown (no price in config)"
    typer.echo("")
    typer.echo(
        f"{len(run.assessed)} proposed, {rejected} failed checks, {dropped} left out, "
        f"{len(run.shown)} shown."
    )
    typer.echo(
        f"{u.calls} calls, {u.input_tokens + u.cache_read_tokens + u.cache_write_tokens} input "
        f"tokens ({u.cache_read_tokens} from cache), {u.output_tokens} output; {cost}; "
        f"{run.seconds:.0f} s."
    )
    if run.answered_by - {run.model}:
        typer.echo(f"Some answers came from a fallback model: {', '.join(sorted(run.answered_by))}")


@app.command("eval")
def eval_(
    ctx: typer.Context,
    golden_dir: Annotated[
        Path | None,
        typer.Argument(help="Folder of golden-set files. Default: <data folder>/golden."),
    ] = None,
    finder: Annotated[
        Literal["baseline", "llm"], typer.Option(help="Finder to score.")
    ] = "baseline",
    provider: Annotated[
        Literal["anthropic", "openai_compatible", "builtin"] | None,
        typer.Option(help="LLM provider for --finder llm. Default: from config."),
    ] = None,
    model: Annotated[
        str | None, typer.Option(help="Model for --finder llm. Default: from config.")
    ] = None,
    shown: Annotated[
        int | None,
        typer.Option(min=1, help="Candidates shown per sermon. Default: from config (8)."),
    ] = None,
    prompt: Annotated[list[str] | None, typer.Option("--prompt", help=PROMPT_HELP)] = None,
    compare: Annotated[
        list[str] | None,
        typer.Option(
            "--compare",
            help="Also score these prompt versions (e.g. candidates=v2) and report both.",
        ),
    ] = None,
) -> None:
    """Score a finder against the golden set and write a markdown report."""
    from churchclips.eval import BaselineFinder, GoldenError
    from churchclips.eval.report import write_comparison
    from churchclips.eval.runner import run_eval

    settings = _settings(ctx)
    k = shown or settings.finder.candidates_shown
    prompts, versus = _parse_prompts(prompt), _parse_prompts(compare)
    if (prompts or versus) and finder != "llm":
        typer.echo("--prompt and --compare need --finder llm.", err=True)
        raise typer.Exit(code=2)
    finders = []
    if finder == "llm":
        from churchclips.core.log import setup_logging

        setup_logging()
        first = _llm_finder(settings, provider, model, prompts)
        finders.append(first)
        if versus:
            finders.append(
                _llm_finder(settings, provider, model, {**prompts, **versus}, first.provider)
            )
    else:
        finders.append(BaselineFinder(settings.clips.target_seconds, settings.clips.max_seconds))
    outcomes = []
    try:
        for chosen in finders:
            outcomes.append(
                run_eval(settings, golden_dir or settings.paths.golden_path, chosen, shown=k)
            )
    except GoldenError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc
    finally:
        _close(getattr(finders[0], "provider", None))

    for s in outcomes[0].sermons:
        if s.skipped:
            typer.echo(f"Skipped {s.id}: {s.skipped}", err=True)
    if not outcomes[0].scored:
        typer.echo("No golden sermon could be scored.", err=True)
        raise typer.Exit(code=1)
    for outcome in outcomes:
        _print_outcome(outcome, k)
    if len(outcomes) == 2:
        path = write_comparison(settings.paths.data_dir, outcomes[0], outcomes[1])
        typer.echo(f"Comparison report: {path}")


def _print_outcome(outcome, k: int) -> None:  # type: ignore[no-untyped-def]
    from churchclips.eval.report import summary_rows

    versions = (outcome.settings.get("finder") or {}).get("prompt_versions")
    label = outcome.finder + (f" (candidates {versions['candidates']})" if versions else "")
    typer.echo(f"{label}: found@{k}")
    for sermon, total, found_count, rate in summary_rows(outcome):
        typer.echo(f"  {sermon:<24} {found_count:>3} of {total:<3} {rate:>5}")
    usage = outcome.settings.get("usage")
    if usage:
        cost = usage["estimated_cost"]
        typer.echo(
            f"LLM usage: {usage['calls']} calls, estimated cost "
            + (f"${cost:.3f}" if cost is not None else "unknown")
        )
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


llm_app = typer.Typer(help="The language model the finder uses.")
app.add_typer(llm_app, name="llm")


@llm_app.command("check")
def llm_check(
    ctx: typer.Context,
    provider: Annotated[
        Literal["anthropic", "openai_compatible", "builtin"] | None,
        typer.Option(help="Default: from config."),
    ] = None,
    model: Annotated[str | None, typer.Option(help="Default: from config.")] = None,
) -> None:
    """Check that the model can be reached and accepts our credentials (no charge)."""
    from churchclips.core.log import setup_logging
    from churchclips.llm import LLMError, get_provider

    setup_logging()
    chosen = None
    try:
        chosen = get_provider(_settings(ctx), provider, model)
        typer.echo(chosen.check())
    except LLMError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc
    finally:
        _close(chosen)


@llm_app.command("install")
def llm_install(
    ctx: typer.Context,
    model: Annotated[
        str | None, typer.Argument(help="Model id. Default: the recommended one.")
    ] = None,
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Download without asking.")] = False,
    build: Annotated[
        str | None,
        typer.Option(help="llama-server build, e.g. windows-x64-vulkan. Default: detected."),
    ] = None,
) -> None:
    """Recommend a local model for this computer, then download it and llama.cpp's server."""
    from churchclips.builtin.catalog import load_catalog
    from churchclips.builtin.download import DownloadError
    from churchclips.builtin.hardware import detect, platform_key
    from churchclips.builtin.install import (
        InstallError,
        install_helper,
        install_model,
        install_server,
        installed_models,
    )
    from churchclips.builtin.recommend import recommend

    settings = _settings(ctx)
    models_dir = settings.paths.models_path
    catalog = load_catalog()
    machine = detect(models_dir)
    installed = {i.model.id for i in installed_models(models_dir, catalog)}
    fits, choice, why = recommend(catalog, machine, installed)

    typer.echo(f"This computer: {machine.describe()}")
    typer.echo("")
    typer.echo(f"  {'Model':<17} {'Download':>9}  {'Needs':>7}  Fit")
    for fit in fits:
        m = fit.model
        mark = "*" if choice and fit.model.id == choice.model.id else " "
        done = " (installed)" if m.id in installed else ""
        need = ("" if m.memory_measured else "~") + f"{m.memory_gb:.0f} GB"
        typer.echo(
            f"{mark} {m.id:<17} {m.size_gb:>6.1f} GB  {need:>7}  {fit.status}: {fit.reason}{done}"
        )
    typer.echo("")
    typer.echo(why)
    for fit in fits:
        if fit.model.notes:
            typer.echo(f"  {fit.model.id}: {fit.model.notes}")
    typer.echo("~ = estimated. All models are licensed Apache-2.0; llama.cpp is MIT.")

    target = model or (choice.model.id if choice else None)
    if target is None:
        raise typer.Exit(code=1)
    picked = next((f for f in fits if f.model.id == target), None)
    if picked is None:
        typer.echo(f"Unknown model {target!r}.", err=True)
        raise typer.Exit(code=2)
    if not picked.usable and picked.model.id not in installed:
        typer.echo(f"{target} won't run well here ({picked.reason}).", err=True)
        if not yes and not typer.confirm("Download it anyway?", default=False):
            raise typer.Exit(code=1)
    server_build = build or settings.llm.builtin.server_build or platform_key(machine)
    if server_build is None:
        typer.echo("There is no llama-server build for this computer.", err=True)
        raise typer.Exit(code=1)
    size = picked.model.size_gb
    if picked.model.id not in installed and not yes:
        prompt = (
            f"Download {picked.model.name} ({size:.1f} GB) and llama-server "
            f"({server_build}) to {models_dir}?"
        )
        if not typer.confirm(prompt, default=True):
            raise typer.Exit(code=1)

    try:
        with _progress_bar("llama-server") as tick:
            install_server(models_dir, catalog, server_build, tick)
        with _progress_bar(picked.model.id) as tick:
            install_model(models_dir, picked.model, tick)
        with _progress_bar("helper model") as tick:
            install_helper(models_dir, picked.model, server_build, tick)
    except (DownloadError, InstallError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc
    typer.echo("")
    typer.echo(f"Installed {picked.model.name}. To use it, put this in churchclips.toml:")
    typer.echo("")
    typer.echo("  [llm]")
    typer.echo('  provider = "builtin"')
    typer.echo("")
    typer.echo("  [llm.builtin]")
    typer.echo(f'  model = "{picked.model.id}"')
    if server_build != platform_key(machine):
        typer.echo(f'  server_build = "{server_build}"')
    typer.echo("")
    typer.echo("Then check it with: churchclips llm check")


class _ProgressBar:
    def __init__(self, label: str) -> None:
        self.label = label
        self.bar = None
        self.last = 0

    def __call__(self, done: int, total: int) -> None:
        if self.bar is None:
            self.bar = typer.progressbar(length=total, label=self.label)
            self.bar.__enter__()
        self.bar.update(done - self.last)
        self.last = done

    def close(self) -> None:
        if self.bar is not None:
            self.bar.__exit__(None, None, None)


class _progress_bar:
    def __init__(self, label: str) -> None:
        self.tick = _ProgressBar(label)

    def __enter__(self) -> _ProgressBar:
        return self.tick

    def __exit__(self, *exc: object) -> None:
        self.tick.close()


@llm_app.command("list")
def llm_list(ctx: typer.Context) -> None:
    """Show the built-in models installed on this computer."""
    from churchclips.builtin.catalog import load_catalog
    from churchclips.builtin.install import installed_models

    settings = _settings(ctx)
    found = installed_models(settings.paths.models_path, load_catalog())
    if not found:
        typer.echo("No built-in models installed. See: churchclips llm install")
        return
    current = settings.llm.builtin.model
    for item in found:
        mark = " (in use)" if item.model.id == current else ""
        typer.echo(f"{item.model.id:<17} {item.size_gb:5.1f} GB  {item.path}{mark}")


@llm_app.command("remove")
def llm_remove(
    ctx: typer.Context,
    model: Annotated[str, typer.Argument(help="Model id to delete from this computer.")],
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Delete without asking.")] = False,
) -> None:
    """Delete a downloaded built-in model to free disk space."""
    from churchclips.builtin.catalog import load_catalog
    from churchclips.builtin.install import remove_model

    settings = _settings(ctx)
    entry = load_catalog().model(model)
    if entry is None:
        typer.echo(f"Unknown model {model!r}.", err=True)
        raise typer.Exit(code=2)
    if not yes and not typer.confirm(
        f"Delete {entry.name} ({entry.size_gb:.1f} GB)? It can be downloaded again later.",
        default=False,
    ):
        raise typer.Exit(code=1)
    if remove_model(settings.paths.models_path, entry):
        typer.echo(f"Deleted {entry.name}.")
    else:
        typer.echo(f"{entry.name} was not installed.")


golden_app = typer.Typer(help="Golden-set files: the clips a person would have picked.")
app.add_typer(golden_app, name="golden")


@golden_app.command("new")
def golden_new(
    ctx: typer.Context,
    sermon: Annotated[str, typer.Argument(help="Sermon video, or its hash (12+ characters).")],
    sermon_id: Annotated[
        str, typer.Option("--id", help="Neutral id and file name, e.g. the date: 2026-11-29.")
    ],
    folder: Annotated[
        Path | None,
        typer.Option("--dir", help="Golden-set folder. Default: <data folder>/golden."),
    ] = None,
) -> None:
    """Write a golden-file skeleton for a transcribed sermon."""
    import re

    from churchclips.core.database import make_engine, make_session_factory, upgrade_database
    from churchclips.core.sermons import SermonNotFound, find_sermon
    from churchclips.eval.golden import golden_skeleton

    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}", sermon_id):
        typer.echo("--id may use letters, digits, '.', '_' and '-' only.", err=True)
        raise typer.Exit(code=2)
    folder = folder or _settings(ctx).paths.golden_path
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
def export(
    ctx: typer.Context,
    sermon: Annotated[str, typer.Argument(help="Sermon video, or its hash (12+ characters).")],
    mp4: Annotated[bool, typer.Option("--mp4", help="Also cut an MP4 per approved clip.")] = False,
    vertical: Annotated[
        bool, typer.Option("--vertical", help="Also make a 9:16 clip per approved clip.")
    ] = False,
    run: Annotated[
        int | None, typer.Option(help="Only this run's clips. Default: every finished run.")
    ] = None,
    out: Annotated[
        Path | None, typer.Option(help="Folder. Default: data/exports/<sermon>-<id>.")
    ] = None,
) -> None:
    """Export the approved clips: a cut list (JSON, CSV) and, with --mp4, the clips."""
    from churchclips.core.database import make_engine, make_session_factory, upgrade_database
    from churchclips.core.sermons import SermonNotFound, find_sermon
    from churchclips.export.render import RenderError, export_clips, export_dir
    from churchclips.ingest import AudioError, find_ffmpeg
    from churchclips.review.board import approved_clips, build_board
    from churchclips.vertical.captions import CaptionError
    from churchclips.vertical.render import VerticalError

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
            board = build_board(session, found.id, run)
            if board.run is None:
                typer.echo("That sermon has no finished run.", err=True)
                raise typer.Exit(code=1)
            if run is not None and not board.only:
                typer.echo(f"There is no such finished run: {run}.", err=True)
                raise typer.Exit(code=1)
            clips = approved_clips(board)
            folder = out or export_dir(settings.paths.data_dir, found, board.run if run else None)

            def progress(done: int, total: int, name: str) -> None:
                if done < total:
                    typer.echo(f"  cutting {done + 1} of {total}: {name}")

            try:
                ffmpeg = find_ffmpeg(settings) if mp4 else None
                files = export_clips(found, clips, folder, ffmpeg, progress)
                if vertical:
                    files += _export_vertical(session, settings, clips, folder / "vertical")
            except (RenderError, AudioError, VerticalError, CaptionError) as exc:
                typer.echo(str(exc), err=True)
                raise typer.Exit(code=1) from exc
    finally:
        engine.dispose()
    typer.echo(f"Wrote {len(files)} files to {folder}")


def _export_vertical(session, settings: Settings, clips, folder: Path) -> list[Path]:  # type: ignore[no-untyped-def]
    from churchclips.export.cutlist import clip_filename
    from churchclips.ingest import find_ffmpeg
    from churchclips.vertical.render import render_vertical
    from churchclips.vertical.service import made_record, settings_for, vertical_clip
    from churchclips.web.routes.common import ffprobe_path

    ffmpeg = find_ffmpeg(settings)
    ffprobe = ffprobe_path(ffmpeg)
    made = []
    for n, c in enumerate(clips, start=1):
        clip = vertical_clip(session, c, settings, ffmpeg, ffprobe)
        own = settings_for(c, settings)
        name = clip_filename(n, c, clip.framing.shape)
        typer.echo(f"  share-ready {n} of {len(clips)}: {name}")
        made.append(render_vertical(ffmpeg, ffprobe, clip, own.vertical, folder / name))
        c.made_from = made_record(clip, own, folder / name)
        session.commit()
    return made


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
    from churchclips.web.app import check_for_updates_in_background
    from churchclips.web.routes.youtube import check_sign_in_in_background

    app_ = create_app(settings)
    check_for_updates_in_background(app_)
    check_sign_in_in_background(app_)
    uvicorn.run(
        app_,
        host=host or settings.web.host,
        port=port or settings.web.port,
    )


if __name__ == "__main__":
    app()


@app.command("app")
def app_window(ctx: typer.Context) -> None:
    """Open ChurchClips Finder in its own window (needs the 'app' extra: uv sync --extra app)."""
    try:
        import webview  # noqa: F401
    except ImportError:
        raise typer.BadParameter(
            "The app window needs pywebview: run `uv sync --extra app`, or use `churchclips serve`."
        ) from None
    from churchclips import desktop

    desktop.run(_settings(ctx))
