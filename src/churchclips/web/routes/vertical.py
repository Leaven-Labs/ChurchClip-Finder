"""Vertical clips on the review page: framing, title, caption fixes, rendering."""

from __future__ import annotations

import subprocess
from dataclasses import replace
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
from churchclips.vertical.framing import enlargement, window_fraction
from churchclips.vertical.render import VerticalError, fingerprint, probe_size, render_vertical
from churchclips.vertical.service import (
    MIN_FOUND,
    caption_words,
    fixes_fit,
    follows,
    framing_of,
    save_captions,
    track_for,
    track_key,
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
DEFAULT_SIZE = (1920, 1080)
"""Assumed when the video can't be read (it has been moved, or ffprobe is missing)."""
SOFT = 2.5
"""Above this enlargement, the page says the picture will look soft."""


def source_size(request: Request, sermon: Sermon) -> tuple[int, int]:
    """The sermon video's width and height, read once per sermon (by its file)."""
    cache: dict[str, tuple[int, int]] = request.app.state.__dict__.setdefault("size_cache", {})
    if sermon.file_hash not in cache:
        try:
            ffprobe = ffprobe_path(find_ffmpeg(settings_of(request)))
            cache[sermon.file_hash] = probe_size(ffprobe, Path(sermon.source_path))
        except (AudioError, VerticalError, OSError):
            return DEFAULT_SIZE
    return cache[sermon.file_hash]


def made_file(request: Request, c: CandidateRow) -> tuple[Path | None, bool]:
    """The share-ready file last made from the clip, if it is still there, and whether the
    clip has changed since in a way that would make a different file."""
    made = c.made_from or {}
    name = made.get("file")
    if not isinstance(name, str) or not name or Path(name).name != name:
        return None, False
    folder = export_dir(settings_of(request).paths.data_dir, c.run.sermon) / "vertical"
    path = folder / name
    if not path.is_file():
        return None, False
    settings = settings_of(request)
    try:
        clip = vertical_clip_for_page(request, c)
    except (VerticalError, CaptionError):
        return path, False
    return path, fingerprint(clip, settings.vertical) != made.get("fingerprint")


def vertical_clip_for_page(request: Request, c: CandidateRow):  # type: ignore[no-untyped-def]
    """The clip as it would be made now, without working out a followed path (a few seconds):
    the path isn't part of what a file is made from."""
    from sqlalchemy.orm import object_session

    session = object_session(c)
    assert session is not None
    return vertical_clip(session, c, settings_of(request).vertical.follow_preacher)


def _range_text(c: CandidateRow) -> str:
    """The clip's sentences as the caption form sends them back, so that a form shown for
    other sentences is recognized."""
    first, last = current_range(c)
    return f"{first}-{last}"


def vertical_context(request: Request, session: Session, c: CandidateRow) -> dict[str, Any]:
    """What the share-ready section of an approved clip's card shows."""
    try:
        words = caption_words(session, c)
        error = None
    except (VerticalError, CaptionError) as exc:
        words, error = [], str(exc)
    corrected = fixes_fit(c, words)
    jobs = request.app.state.jobs
    run = c.run
    done, changed = made_file(request, c)
    follow = follows(c, settings_of(request).vertical.follow_preacher)
    framing = framing_of(c)
    size = source_size(request, run.sermon)
    window = window_fraction(*size, framing)
    soft = enlargement(*size, framing)
    preview = []
    found = None
    key_ok = bool(
        c.track
        and c.start_time is not None
        and c.end_time is not None
        and c.track.get("key") == track_key(c, window)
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
        "crop": framing.x,
        "framing": framing,
        "window": window,
        "soft": (
            f"This will look soft: the picture is enlarged {soft:.1f}\u00d7."
            if soft > SOFT
            else None
        ),
        "frame_t": (c.start_time or 0) + min(2.0, ((c.end_time or 0) - (c.start_time or 0)) / 2),
        "caption": " ".join(w.text for w in words),
        "caption_range": _range_text(c),
        "corrected": corrected,
        "set_aside": bool(c.caption_words) and not corrected and error is None,
        "title": c.title_override if c.title_override is not None else c.title,
        "error": error,
        "job": jobs.find("vertical", str(c.id)),
        "done": str(done) if done else None,
        "changed": changed,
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
            framing = replace(framing_of(c), x=min(1.0, max(0.0, crop_x)))
            c.framing = framing.to_json()
            sermon.last_framing = c.framing  # the next clip starts here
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
                follow = settings.vertical.follow_preacher
                clip = vertical_clip(session, c, follow, ffmpeg, ffprobe)
                dest = (
                    export_dir(settings.paths.data_dir, c.run.sermon)
                    / "vertical"
                    / clip_filename(number, c, clip.framing.shape)
                )
                try:
                    session.commit()  # keep a computed track for next time
                except StaleDataError:
                    session.rollback()  # removed while its path was being worked out
                    continue
                done.append(str(render_vertical(ffmpeg, ffprobe, clip, settings.vertical, dest)))
                c.made_from = {
                    "file": dest.name,
                    "fingerprint": fingerprint(clip, settings.vertical),
                }
                try:
                    session.commit()
                except StaleDataError:
                    session.rollback()  # removed while it was being made: the file stays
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
