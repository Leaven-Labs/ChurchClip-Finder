"""Cut lists (JSON, CSV), MP4 export and preview copies, as downloads or background jobs."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, Response

from churchclips.core.models import Sermon
from churchclips.export.cutlist import CSV_ENCODING, slug, to_csv, to_json
from churchclips.export.render import export_clips, export_dir, make_proxy
from churchclips.ingest import find_ffmpeg
from churchclips.review.service import runs_for
from churchclips.web.app import templates
from churchclips.web.jobs import Job
from churchclips.web.routes.common import (
    approved_of_sermon,
    not_found,
    session_for,
    settings_of,
)

router = APIRouter()


def _download(request: Request, sermon_id: int, kind: str) -> Response:
    with session_for(request) as session:
        sermon, clips = approved_of_sermon(session, sermon_id)
        if not clips and not any(r.status == "succeeded" for r in runs_for(session, sermon_id)):
            raise HTTPException(409, "No approved clips: this sermon has no finished run.")
        name = f"{slug(sermon.title)}-clips.{kind}"
        body, media = (
            (to_json(sermon, clips), "application/json")
            if kind == "json"
            else (to_csv(clips).encode(CSV_ENCODING), "text/csv; charset=utf-8")
        )
        return Response(
            body,
            media_type=media,
            headers={"Content-Disposition": f'attachment; filename="{name}"'},
        )


@router.get("/sermons/{sermon_id}/clips.json")
def clips_json(request: Request, sermon_id: int) -> Response:
    return _download(request, sermon_id, "json")


@router.get("/sermons/{sermon_id}/clips.csv")
def clips_csv(request: Request, sermon_id: int) -> Response:
    return _download(request, sermon_id, "csv")


def _job(request: Request, job: Job | None) -> HTMLResponse:
    response = templates.TemplateResponse(request, "partials/job.html", {"job": job})
    if job is not None and job.kind == "vertical" and job.status != "running":
        response.headers["HX-Trigger"] = "clipfile"  # a clip was made: it can go to YouTube
    return response


@router.post("/sermons/{sermon_id}/export", response_class=HTMLResponse)
def start_export(request: Request, sermon_id: int) -> HTMLResponse:
    settings = settings_of(request)
    sessions = request.app.state.sessions

    def work(job: Job) -> None:
        with sessions() as session:
            sermon, clips = approved_of_sermon(session, sermon_id)
            out = export_dir(settings.paths.data_dir, sermon)

            def progress(done: int, total: int, name: str) -> None:
                job.progress = done / total if total else 1.0
                job.message = f"Clip {min(done + 1, total)} of {total}" if done < total else ""

            files = export_clips(sermon, clips, out, find_ffmpeg(settings), progress)
            job.result = [str(f) for f in files]
            job.message = f"{len(files) - 2} clips and the cut list in {out}"

    with session_for(request) as session:
        if session.get(Sermon, sermon_id) is None:
            raise not_found("Sermon")
    job = request.app.state.jobs.start("export", str(sermon_id), work)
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


@router.get("/sermons/{sermon_id}/export-panel", response_class=HTMLResponse)
def export_panel(request: Request, sermon_id: int) -> HTMLResponse:
    with session_for(request) as session:
        sermon, clips = approved_of_sermon(session, sermon_id)
        return templates.TemplateResponse(
            request,
            "partials/export_panel.html",
            {
                "sermon": sermon,
                "approved": len(clips),
                "export_job": request.app.state.jobs.find("export", str(sermon_id)),
            },
        )


@router.get("/jobs/{job_id}", response_class=HTMLResponse)
def job_status(request: Request, job_id: int) -> HTMLResponse:
    return _job(request, request.app.state.jobs.get(job_id))
