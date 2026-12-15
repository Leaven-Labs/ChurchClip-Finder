"""Adding a sermon from the app: transcribe it and find its clips, as a background job."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import select

from churchclips.core.models import Sermon
from churchclips.core.settings import Settings
from churchclips.web.app import templates
from churchclips.web.jobs import Job
from churchclips.web.routes.common import session_for, settings_of

router = APIRouter()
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
        from churchclips.finder.llm_finder import LLMFinder
        from churchclips.finder.service import run_and_store
        from churchclips.llm import LLMError, get_provider
        from churchclips.transcribe.pipeline import transcribe_video

        def transcribing(stage: str, share: float | None) -> None:
            job.message = f"{video.name}: {stage}"
            job.progress = 0.6 * share if share is not None else job.progress

        summary = transcribe_video(settings, video, progress=transcribing)
        job.progress = 0.6
        job.message = f"{video.name}: transcribed. Finding clips…"
        job.link, job.link_label = f"/sermons/{summary.sermon_id}", "Review it"
        try:
            provider = get_provider(settings)
        except LLMError as exc:
            raise RuntimeError(
                f"Transcribed, but no model is set up to find clips: {exc} "
                "Choose one on the Settings page, then run it again."
            ) from None
        finder = LLMFinder(settings, provider)
        finder.progress = lambda stage: setattr(job, "message", f"{video.name}: {stage}")
        try:
            with sessions() as session:
                sermon = session.get(Sermon, summary.sermon_id)
                assert sermon is not None
                stored = run_and_store(
                    session, finder, sermon, shown=settings.finder.candidates_shown
                )
        finally:
            close = getattr(provider, "close", None)
            if callable(close):
                close()
        if stored.error:
            raise RuntimeError(f"The finder stopped: {stored.error}")
        shown = len(stored.finder_run.shown) if stored.finder_run else 0
        job.message = f"{video.name}: {shown} clips found."

    job = request.app.state.jobs.start("add", str(video.resolve()), work)
    return templates.TemplateResponse(request, "partials/job.html", {"job": job})
