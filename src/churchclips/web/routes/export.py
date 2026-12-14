"""Cut lists (JSON, CSV), MP4 export and preview copies, as downloads or background jobs."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, Response

from churchclips.core.models import Run, Sermon
from churchclips.export.cutlist import slug, to_csv, to_json
from churchclips.export.render import export_dir, export_run, make_proxy
from churchclips.ingest import find_ffmpeg
from churchclips.web.app import templates
from churchclips.web.jobs import Job
from churchclips.web.routes.common import not_found, session_for, settings_of

router = APIRouter()


def _run(request: Request, run_id: int):  # type: ignore[no-untyped-def]
    session = request.app.state.sessions()
    run = session.get(Run, run_id)
    if run is None:
        session.close()
        raise not_found("Run")
    return session, run


@router.get("/runs/{run_id}/clips.json")
def clips_json(request: Request, run_id: int) -> Response:
    session, run = _run(request, run_id)
    with session:
        name = f"{slug(run.sermon.title)}-run{run.id}-clips.json"
        return Response(
            to_json(run),
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="{name}"'},
        )


@router.get("/runs/{run_id}/clips.csv")
def clips_csv(request: Request, run_id: int) -> Response:
    session, run = _run(request, run_id)
    with session:
        name = f"{slug(run.sermon.title)}-run{run.id}-clips.csv"
        return Response(
            to_csv(run),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{name}"'},
        )


def _job(request: Request, job: Job | None) -> HTMLResponse:
    return templates.TemplateResponse(request, "partials/job.html", {"job": job})


@router.post("/runs/{run_id}/export", response_class=HTMLResponse)
def start_export(request: Request, run_id: int) -> HTMLResponse:
    settings = settings_of(request)
    sessions = request.app.state.sessions

    def work(job: Job) -> None:
        with sessions() as session:
            run = session.get(Run, run_id)
            assert run is not None
            out = export_dir(settings.paths.data_dir, run)

            def progress(done: int, total: int, name: str) -> None:
                job.progress = done / total if total else 1.0
                job.message = f"Clip {min(done + 1, total)} of {total}" if done < total else ""

            files = export_run(run, out, find_ffmpeg(settings), progress)
            job.result = [str(f) for f in files]
            job.message = f"{len(files) - 2} clips and the cut list in {out}"

    job = request.app.state.jobs.start("export", str(run_id), work)
    return _job(request, job)


@router.post("/sermons/{sermon_id}/proxy", response_class=HTMLResponse)
def start_proxy(request: Request, sermon_id: int) -> HTMLResponse:
    settings = settings_of(request)
    sessions = request.app.state.sessions

    def work(job: Job) -> None:
        with sessions() as session:
            sermon = session.get(Sermon, sermon_id)
            assert sermon is not None
            dest = settings.paths.data_dir / "proxies" / f"{sermon.file_hash}.mp4"

            def progress(share: float) -> None:
                job.progress, job.message = share, f"{share:.0%}"

            make_proxy(
                find_ffmpeg(settings),
                Path(sermon.source_path),
                dest,
                sermon.duration_seconds,
                progress,
            )
            sermon.proxy_path = str(dest)
            session.commit()
            job.message = "Preview copy ready: reload the page."

    with session_for(request) as session:
        if session.get(Sermon, sermon_id) is None:
            raise not_found("Sermon")
    job = request.app.state.jobs.start("proxy", str(sermon_id), work)
    return _job(request, job)


@router.get("/runs/{run_id}/export-panel", response_class=HTMLResponse)
def export_panel(request: Request, run_id: int) -> HTMLResponse:
    session, run = _run(request, run_id)
    with session:
        return templates.TemplateResponse(
            request,
            "partials/export_panel.html",
            {
                "view": SimpleNamespace(run=run),
                "approved": sum(1 for c in run.candidates if c.status == "approved"),
                "export_job": request.app.state.jobs.find("export", str(run_id)),
            },
        )


@router.get("/jobs/{job_id}", response_class=HTMLResponse)
def job_status(request: Request, job_id: int) -> HTMLResponse:
    return _job(request, request.app.state.jobs.get(job_id))
