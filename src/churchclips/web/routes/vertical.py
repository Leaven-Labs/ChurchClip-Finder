"""Vertical clips on the review page: framing, title, caption fixes, rendering."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import ObjectDeletedError, StaleDataError

from churchclips.core.models import CandidateRow, Sermon
from churchclips.export.cutlist import clip_filename
from churchclips.export.render import export_dir
from churchclips.ingest import AudioError, find_ffmpeg
from churchclips.review.service import ClipGone, current_range, editing
from churchclips.vertical.captions import CaptionError
from churchclips.vertical.framing import window_fraction
from churchclips.vertical.render import VerticalError, probe_size, render_vertical
from churchclips.vertical.service import (
    MIN_FOUND,
    caption_words,
    default_crop,
    fixes_fit,
    follows,
    save_captions,
    track_for,
    vertical_clip,
)
from churchclips.vertical.tracking import Track
from churchclips.web.app import templates
from churchclips.web.cards import card_response
from churchclips.web.jobs import Job
from churchclips.web.routes.common import (
    approved_of_sermon,
    ffprobe_path,
    not_found,
    session_for,
    settings_of,
)

router = APIRouter()
DEFAULT_WINDOW = (1080 * 9 / 16) / 1920  # a 16:9 source


def window_for(request: Request, sermon: Sermon) -> float:
    """The 9:16 window's share of the source width, read once per sermon."""
    cache: dict[int, float] = request.app.state.__dict__.setdefault("window_cache", {})
    if sermon.id not in cache:
        try:
            ffprobe = ffprobe_path(find_ffmpeg(settings_of(request)))
            cache[sermon.id] = window_fraction(*probe_size(ffprobe, Path(sermon.source_path)))
        except (AudioError, VerticalError, OSError):
            return DEFAULT_WINDOW
    return cache[sermon.id]


def _range_text(c: CandidateRow) -> str:
    """The clip's sentences as the caption form sends them back, so that a form shown for
    other sentences is recognized."""
    first, last = current_range(c)
    return f"{first}-{last}"


def vertical_context(
    request: Request, session: Session, c: CandidateRow, position: int | None
) -> dict[str, Any]:
    """What the Vertical section of an approved candidate's card shows. ``position`` is
    the clip's file number, the same one the render job gives it."""
    try:
        words = caption_words(session, c)
        error = None
    except (VerticalError, CaptionError) as exc:
        words, error = [], str(exc)
    corrected = fixes_fit(c, words)
    jobs = request.app.state.jobs
    run = c.run
    out = export_dir(settings_of(request).paths.data_dir, run.sermon) / "vertical"
    done = out / clip_filename(position, c) if position else None
    follow = follows(c, settings_of(request).vertical.follow_preacher)
    preview = []
    found = None
    key_ok = bool(
        c.track
        and c.start_time is not None
        and c.end_time is not None
        and c.track.get("key")
        == [round(c.start_time, 3), round(c.end_time, 3), round(default_crop(c), 3)]
    )
    if follow and key_ok:
        tr = Track.from_json(c.track)
        found = tr.found
        span = (c.end_time or 0) - (c.start_time or 0)
        for share, label in ((0.05, "Start"), (0.5, "Middle"), (0.95, "End")):
            t = span * share
            preview.append({"label": label, "t": (c.start_time or 0) + t, "center": tr.at(t)})
    return {
        "follow": follow,
        "preview": preview,
        "found": found,
        "followable": found is None or found >= MIN_FOUND,
        "crop": default_crop(c),
        "window": window_for(request, run.sermon),
        "frame_t": (c.start_time or 0) + min(2.0, ((c.end_time or 0) - (c.start_time or 0)) / 2),
        "caption": " ".join(w.text for w in words),
        "caption_range": _range_text(c),
        "corrected": corrected,
        "set_aside": bool(c.caption_words) and not corrected and error is None,
        "title": c.title_override if c.title_override is not None else c.title,
        "error": error,
        "job": jobs.find("vertical", str(c.id)),
        "done": str(done) if done and done.is_file() else None,
    }


@router.get("/media/sermons/{sermon_id}/frame")
def frame(request: Request, sermon_id: int, t: float = 0.0) -> FileResponse:
    """A still from the original video at time t, for framing (cached)."""
    with session_for(request) as session:
        sermon = session.get(Sermon, sermon_id)
        if sermon is None:
            raise not_found("Sermon")
        source = Path(sermon.source_path)
        if not source.is_file():
            raise HTTPException(404, "The video is no longer there.")
        t = max(0.0, min(t, (sermon.duration_seconds or t) - 0.1))
        frames = settings_of(request).paths.data_dir / "frames"
        still = frames / f"{sermon.file_hash[:16]}-{t:.1f}.jpg"
        if not still.is_file():
            frames.mkdir(parents=True, exist_ok=True)
            try:
                ffmpeg = find_ffmpeg(settings_of(request))
            except AudioError as exc:
                raise HTTPException(500, str(exc)) from None
            subprocess.run(
                [
                    str(ffmpeg), "-nostdin", "-v", "error", "-y", "-ss", f"{t:.2f}",
                    "-i", str(source), "-frames:v", "1", "-vf", "scale=960:-2", str(still),
                ],
                capture_output=True, check=False, timeout=60,
            )  # fmt: skip
            if not still.is_file():
                raise HTTPException(500, "Could not read a frame from the video.")
        return FileResponse(still, media_type="image/jpeg")


def _commit(session: Session, candidate_id: int) -> None:
    try:
        session.commit()
    except StaleDataError:
        session.rollback()
        raise ClipGone(candidate_id) from None  # removed since it was loaded


@router.post("/candidates/{candidate_id}/vertical", response_class=HTMLResponse)
def save_vertical(
    request: Request,
    candidate_id: int,
    crop_x: float | None = Form(None),
    title: str | None = Form(None),
    caption: str | None = Form(None),
    caption_range: str | None = Form(None),
    follow: str | None = Form(None),
) -> HTMLResponse:
    with session_for(request) as session:
        c = session.get(CandidateRow, candidate_id)
        if c is None:
            raise not_found("Candidate")
        sermon = c.run.sermon  # loaded before anything changes, so only a commit writes
        if crop_x is not None:
            c.crop_x = min(1.0, max(0.0, crop_x))
            sermon.last_crop_x = c.crop_x  # the next clip starts here
        if follow is not None:
            c.follow_preacher = follow == "true"
        _commit(session, candidate_id)  # before the slow part, which would keep the database locked
        if follows(c, settings_of(request).vertical.follow_preacher) and c.status == "approved":
            # Work out the path now (a few seconds), so the preview shows where it goes.
            try:
                ffmpeg = find_ffmpeg(settings_of(request))
                track_for(c, ffmpeg, ffprobe_path(ffmpeg))
            except AudioError:
                pass
        _commit(session, candidate_id)
        message = None
        try:
            with editing(session, candidate_id) as c:
                if title is not None:
                    title = " ".join(title.split())
                    c.title_override = title if title != c.title else None
                if caption is not None:
                    if caption_range in (None, _range_text(c)):
                        save_captions(session, c, caption)
                    else:
                        message = (
                            "This clip's sentences changed after the page showed them, so the "
                            "caption words were not saved. Check them below and save again."
                        )
        except (CaptionError, VerticalError) as exc:
            message = str(exc)
        return card_response(request, session, c, message)


def _render_job(request: Request, candidate_ids: list[int], key: str) -> Job:
    settings = settings_of(request)
    sessions = request.app.state.sessions

    def work(job: Job) -> None:
        ffmpeg = find_ffmpeg(settings)
        ffprobe = ffprobe_path(ffmpeg)
        with sessions() as session:
            done = []
            numbers: dict[int, dict[int, int]] = {}  # per sermon, as at the start
            for cid in candidate_ids:
                first = session.get(CandidateRow, cid)
                if first is not None and first.run.sermon_id not in numbers:
                    sermon_id = first.run.sermon_id
                    clips = approved_of_sermon(session, sermon_id)[1]
                    numbers[sermon_id] = {a.id: i for i, a in enumerate(clips, start=1)}
            for n, cid in enumerate(candidate_ids):
                try:  # read again: it may have been removed or changed since the start
                    c = session.get(CandidateRow, cid, populate_existing=True)
                except ObjectDeletedError:
                    c = None
                if c is None or c.status != "approved":
                    continue
                number = numbers.get(c.run.sermon_id, {}).get(cid)
                if number is None:
                    continue
                job.progress, job.message = (
                    n / len(candidate_ids),
                    f"Clip {n + 1} of {len(candidate_ids)}",
                )
                dest = (
                    export_dir(settings.paths.data_dir, c.run.sermon)
                    / "vertical"
                    / clip_filename(number, c)
                )
                follow = settings.vertical.follow_preacher
                clip = vertical_clip(session, c, follow, ffmpeg, ffprobe)
                try:
                    session.commit()  # keep a computed track for next time
                except StaleDataError:
                    session.rollback()  # removed while its path was being worked out
                    continue
                done.append(str(render_vertical(ffmpeg, ffprobe, clip, settings.vertical, dest)))
            job.result = done
            folder = Path(done[0]).parent if done else None
            job.message = (
                f"{len(done)} vertical clip(s) in {folder}" if done else "Nothing to make."
            )

    return request.app.state.jobs.start("vertical", key, work)


@router.post("/candidates/{candidate_id}/vertical/render", response_class=HTMLResponse)
def render_one(request: Request, candidate_id: int) -> HTMLResponse:
    with session_for(request) as session:
        c = session.get(CandidateRow, candidate_id)
        if c is None:
            raise not_found("Candidate")
        if c.status != "approved":
            return card_response(request, session, c, "Approve the clip first.")
    job = _render_job(request, [candidate_id], str(candidate_id))
    return templates.TemplateResponse(request, "partials/job.html", {"job": job})


@router.post("/sermons/{sermon_id}/vertical", response_class=HTMLResponse)
def render_all(request: Request, sermon_id: int) -> HTMLResponse:
    with session_for(request) as session:
        ids = [c.id for c in approved_of_sermon(session, sermon_id)[1]]
    job = _render_job(request, ids, f"sermon-{sermon_id}")
    return templates.TemplateResponse(request, "partials/job.html", {"job": job})
