"""Adding a sermon from the app: transcribe it and find its clips, as a background job."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import select

from churchclips.core.models import Sermon
from churchclips.core.settings import Settings
from churchclips.web.app import templates
from churchclips.web.jobs import Job, step
from churchclips.web.model_status import status as model_status
from churchclips.web.routes.common import not_found, session_for, settings_of

router = APIRouter()
TRANSCRIBE_SHARE = 0.4
"""Transcribing is about the first 40% of adding a sermon; finding clips the rest."""
VIDEO_SUFFIXES = {".mp4", ".mov", ".m4v", ".mkv", ".avi", ".mts", ".webm"}


def video_folders(settings: Settings) -> list[Path]:
    """Where sermon videos usually are: Movies (Mac) or Videos (Windows), and the
    folder above the data folder."""
    home = Path.home()
    folders = [home / "Movies", home / "Videos", settings.paths.data_dir.parent]
    seen, out = set(), []
    for f in folders:
        key = str(f.resolve()) if f.exists() else str(f)
        if f.is_dir() and key not in seen:
            seen.add(key)
            out.append(f)
    return out


def new_videos(settings: Settings, known: set[str]) -> list[Path]:
    """Videos in those folders (not their subfolders) that aren't added yet, newest first."""
    found: dict[str, Path] = {}
    for folder in video_folders(settings):
        try:
            entries = list(folder.iterdir())
        except OSError:
            continue
        for f in entries:
            if f.suffix.lower() in VIDEO_SUFFIXES and f.is_file() and not f.name.startswith("."):
                key = str(f.resolve())
                if key not in known:
                    found[key] = f
    return sorted(found.values(), key=lambda f: f.stat().st_mtime, reverse=True)


class NoModelError(RuntimeError):
    """No model is set up to find clips (the transcript, if any, is kept)."""


def find_clips(  # type: ignore[no-untyped-def]
    settings: Settings, sessions, sermon_id: int, job: Job, name: str, start: float = 0.0
) -> None:
    """Run the finder on a transcribed sermon, reporting progress on ``job``."""
    from churchclips.finder.llm_finder import LLMFinder
    from churchclips.finder.service import run_and_store
    from churchclips.llm import LLMError, get_provider

    step(job, f"{name}: finding clips…", start, start, 0)
    job.link, job.link_label = f"/sermons/{sermon_id}", "Open the sermon"
    try:
        provider = get_provider(settings)
    except LLMError as exc:
        job.needs_model = True
        raise NoModelError(f"No model is ready to find clips: {exc}") from None
    finder = LLMFinder(settings, provider)
    width = 1.0 - start
    finder.progress = lambda stage, a, b, seconds: step(
        job, f"{name}: {stage}", start + width * a, start + width * b, seconds
    )
    try:
        with sessions() as session:
            sermon = session.get(Sermon, sermon_id)
            if sermon is None:
                raise RuntimeError("That sermon is no longer in the app.")
            stored = run_and_store(session, finder, sermon, shown=settings.finder.candidates_shown)
    finally:
        close = getattr(provider, "close", None)
        if callable(close):
            close()
    if stored.error:
        job.needs_model = _model_problem(stored.error)
        raise RuntimeError(f"The finder stopped: {stored.error}")
    shown = len(stored.finder_run.shown) if stored.finder_run else 0
    job.message = f"{name}: {shown} clips found."
    job.link_label = "Review the clips"


def _model_problem(error: str) -> bool:
    """Does this finder error mean the model itself isn't set up or reachable?"""
    words = (
        "credentials",
        "sign in",
        "couldn't be reached",
        "not installed",
        "no model",
        "api key",
    )
    return any(w in error.lower() for w in words)


@router.post("/sermons/{sermon_id}/find", response_class=HTMLResponse)
def find_again(request: Request, sermon_id: int) -> HTMLResponse:
    """Find clips for a sermon already in the app (after setting up a model, or to try another)."""
    app = request.app
    sessions = app.state.sessions
    with session_for(request) as session:
        sermon = session.get(Sermon, sermon_id)
        if sermon is None:
            raise not_found("Sermon")
        name = sermon.title

    def work(job: Job) -> None:
        find_clips(app.state.settings, sessions, sermon_id, job, name)  # the model chosen now

    job = request.app.state.jobs.start("find", str(sermon_id), work)
    return templates.TemplateResponse(request, "partials/job.html", {"job": job})


@router.get("/", response_class=HTMLResponse)
@router.get("/sermons/new", response_class=HTMLResponse)
def add_page(request: Request) -> HTMLResponse:
    settings = settings_of(request)
    with session_for(request) as session:
        known = {str(Path(p).resolve()) for p in session.scalars(select(Sermon.source_path))}
    jobs = [j for j in request.app.state.jobs.all() if j.kind == "add"]
    return templates.TemplateResponse(
        request,
        "add.html",
        {
            "videos": new_videos(settings, known),
            "folders": video_folders(settings),
            "provider": settings.llm.provider,
            "status": model_status(settings),
            "jobs": sorted(jobs, key=lambda j: -j.id),
        },
    )


@router.post("/sermons/new", response_class=HTMLResponse)
def add_sermon(request: Request, path: str = Form(...)) -> HTMLResponse:
    video = Path(path.strip().strip('"')).expanduser()
    if not video.is_file() or video.suffix.lower() not in VIDEO_SUFFIXES:
        job = Job(0, "add", path, status="failed", message=f"Not a video file: {video}")
        return templates.TemplateResponse(request, "partials/job.html", {"job": job})
    settings = settings_of(request)
    sessions = request.app.state.sessions

    def work(job: Job) -> None:
        from churchclips.transcribe.pipeline import transcribe_video

        def transcribing(stage: str, share: float | None) -> None:
            if share is None:
                step(job, f"{video.name}: {stage}")
            else:  # exact: how much of the sermon is transcribed
                step(
                    job,
                    f"{video.name}: {stage}",
                    TRANSCRIBE_SHARE * share,
                    TRANSCRIBE_SHARE * share,
                )

        summary = transcribe_video(settings, video, progress=transcribing)
        job.link, job.link_label = f"/sermons/{summary.sermon_id}", "Open the sermon"
        find_clips(settings, sessions, summary.sermon_id, job, video.name, start=TRANSCRIBE_SHARE)

    job = request.app.state.jobs.start("add", str(video.resolve()), work)
    return templates.TemplateResponse(request, "partials/job.html", {"job": job})
