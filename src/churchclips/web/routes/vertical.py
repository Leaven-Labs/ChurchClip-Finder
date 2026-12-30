"""Vertical clips on the review page: framing, title, caption fixes, rendering."""

from __future__ import annotations

import io
import re
import subprocess
from dataclasses import replace
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, Response
from PIL import Image
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import ObjectDeletedError, StaleDataError

from churchclips.core.models import CandidateRow, LookRow, Sermon
from churchclips.core.settings import Settings
from churchclips.export.cutlist import clip_filename
from churchclips.export.render import export_dir
from churchclips.ingest import AudioError, find_ffmpeg
from churchclips.review.service import ClipGone, current_range, editing
from churchclips.vertical import fonts
from churchclips.vertical.captions import CaptionError
from churchclips.vertical.framing import SHAPES, Framing, enlargement, window_fraction
from churchclips.vertical.looks import (
    BUILT_IN,
    CLASSIC,
    LOW_CONTRAST,
    NAMES,
    LookError,
    contrast,
    default_look,
    look_for_words,
    look_of,
    resolve,
    save_look,
)
from churchclips.vertical.preview import still
from churchclips.vertical.render import VerticalError, probe_size, render_vertical
from churchclips.vertical.service import (
    MIN_FOUND,
    caption_words,
    clip_look,
    fixes_fit,
    follows,
    framing_of,
    made_file,
    made_record,
    save_captions,
    settings_for,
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
from churchclips.web.routes.youtube import clip_strip, latest, upload_context
from churchclips.youtube.service import BUSY, active

router = APIRouter()
HARD_TO_READ = "The text may be hard to read against what is behind it."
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


def soft_note(times: float) -> str | None:
    """Said when the picture is enlarged so much that it will look soft."""
    if times <= SOFT:
        return None
    return f"This will look soft: the picture is enlarged {times:.1f}\u00d7."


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
    done, changed = made_file(session, c, settings_of(request))
    sent = latest(session, c.id)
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
        "soft": soft_note(soft),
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
        "youtube": clip_strip(request, session, c, done is not None, changed),
        "upload": upload_context(request, sent) if sent else None,
        **look_context(request, session, c, words),
        "source_w": size[0],
        "source_h": size[1],
        "shapes": list(SHAPES),
        "draft_job": jobs.find("draft", str(c.id)),
        "draft": draft_path(request, c).is_file(),
    }


def look_context(
    request: Request, session: Session, c: CandidateRow, words: list[Any]
) -> dict[str, Any]:
    """The clip's look and what the look controls offer: built-in and saved looks, fonts,
    and the notes about it (hard to read, font missing, look removed)."""
    settings = settings_of(request)
    look, notes = clip_look(session, c, settings, words)
    stored = c.look if isinstance(c.look, dict) else {}
    if contrast(look) < LOW_CONTRAST:
        notes.append(HARD_TO_READ)
    own = settings_for(c, settings).vertical
    return {
        "show_captions": own.captions,
        "show_title": own.title,
        "look": look,
        "look_base": stored.get("base") or "",
        "look_notes": notes,
        "looks_built_in": [(k, NAMES[k]) for k in BUILT_IN],
        "looks_saved": [
            (f"saved:{r.id}", r.name) for r in session.query(LookRow).order_by(LookRow.name)
        ],
        "fonts": [(f.key, f.name) for f in fonts.available()],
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
            done, being_sent = [], 0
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
                if active(session, candidate_id=cid):
                    being_sent += 1  # its file is what the person confirmed
                    continue
                job.progress, job.message = (
                    n / len(candidate_ids),
                    f"Clip {n + 1} of {len(candidate_ids)}",
                )
                clip = vertical_clip(session, c, settings, ffmpeg, ffprobe)
                own = settings_for(c, settings)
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
                done.append(str(render_vertical(ffmpeg, ffprobe, clip, own.vertical, dest)))
                c.made_from = made_record(clip, own, dest)
                try:
                    session.commit()
                except StaleDataError:
                    session.rollback()  # removed while it was being made: the file stays
            job.result = done
            folder = Path(done[0]).parent if done else None
            job.message = (
                f"{len(done)} share-ready clip(s) in {folder}" if done else "Nothing to make."
            )
            if being_sent:
                job.message += f" {being_sent} being sent to YouTube, so left as made before."

    return request.app.state.jobs.start("vertical", key, work)


@router.post("/candidates/{candidate_id}/vertical/render", response_class=HTMLResponse)
def render_one(request: Request, candidate_id: int) -> HTMLResponse:
    with session_for(request) as session:
        c = session.get(CandidateRow, candidate_id)
        if c is None:
            raise not_found("Candidate")
        if c.status != "approved":
            return card_response(request, session, c, "Approve the clip first.")
        if active(session, candidate_id=candidate_id):
            return card_response(request, session, c, BUSY)
    job = _render_job(request, [candidate_id], str(candidate_id))
    return templates.TemplateResponse(request, "partials/job.html", {"job": job})


@router.post("/sermons/{sermon_id}/vertical", response_class=HTMLResponse)
def render_all(request: Request, sermon_id: int) -> HTMLResponse:
    with session_for(request) as session:
        ids = [c.id for c in approved_of_sermon(session, sermon_id)[1]]
    job = _render_job(request, ids, f"sermon-{sermon_id}")
    return templates.TemplateResponse(request, "partials/job.html", {"job": job})


# --- the clip's framing and look, with a preview and a draft -----------------------------------

LOOK_FIELDS = ("font", "weight", "size", "text", "spoken", "edge", "behind", "highlight", "words",
               "position", "caps")  # fmt: skip
LOOK_REF = re.compile(r"^(classic|bold|clean|boxed|warm|saved:[0-9]+)$")


def source_still(request: Request, sermon: Sermon, t: float) -> Image.Image:
    """A frame of the sermon video at its own size, at time t (kept, like the stills for
    framing). Raises HTTPException when it can't be read."""
    source = Path(sermon.source_path)
    if not source.is_file():
        raise HTTPException(404, "The video is no longer there.")
    frames = settings_of(request).paths.data_dir / "frames"
    still = frames / f"{sermon.file_hash[:16]}-{t:.1f}-full.png"
    if not still.is_file():
        frames.mkdir(parents=True, exist_ok=True)
        try:
            ffmpeg = find_ffmpeg(settings_of(request))
        except AudioError as exc:
            raise HTTPException(500, str(exc)) from None
        subprocess.run(
            [
                str(ffmpeg), "-nostdin", "-v", "error", "-y", "-ss", f"{t:.2f}",
                "-i", str(source), "-frames:v", "1", str(still),
            ],
            capture_output=True, check=False, timeout=60,
        )  # fmt: skip
        if not still.is_file():
            raise HTTPException(500, "Could not read a frame from the video.")
    with Image.open(still) as picture:
        return picture.convert("RGB")


def _number(form: Any, name: str, low: float, high: float) -> float | None:
    value = form.get(name)
    if value in (None, ""):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise HTTPException(422, f"{name} must be a number.") from None
    if not low <= number <= high:
        raise HTTPException(422, f"{name} must be from {low:g} to {high:g}.")
    return number


def framing_from(form: Any, base: Framing) -> Framing:
    """A framing from sent values; anything not sent stays as it is. Out of range: 422."""
    shape = form.get("shape") or base.shape
    if shape not in SHAPES:
        raise HTTPException(422, "Unknown shape.")
    zoom = _number(form, "zoom", 1.0, 2.0)
    x = _number(form, "x", 0.0, 1.0)
    y = _number(form, "y", 0.0, 1.0)
    return Framing(
        shape,
        base.zoom if zoom is None else zoom,
        base.x if x is None else x,
        base.y if y is None else y,
    )


def look_from(
    form: Any, session: Session, c: CandidateRow, settings: Settings
) -> tuple[str | None, dict[str, Any]]:
    """The base look and the tweaks sent; tweaks equal to the base are dropped. A different
    base look starts fresh: the other controls still show the old look's values, so they are
    not taken as tweaks. Out of range or unknown: 422."""
    stored = c.look if isinstance(c.look, dict) else {}
    # A stored base that was removed counts as the default, as the page shows it.
    kept = stored.get("base") or ""
    if kept and (not LOOK_REF.match(kept) or resolve(kept, session) is None):
        kept = ""
    base_ref = form.get("base", kept)
    fresh = "base" in form and (base_ref or None) != (kept or None)
    if base_ref and not LOOK_REF.match(base_ref):
        raise HTTPException(422, "Unknown look.")
    if base_ref and resolve(base_ref, session) is None:
        raise HTTPException(422, "That look was removed.")
    tweaks = {} if fresh else dict(stored.get("tweaks") or {})
    checks: dict[str, tuple[float, float]] = {
        "size": (60, 160), "words": (1, 4), "position": (0.1, 0.9), "weight": (100, 900)
    }  # fmt: skip
    for name in LOOK_FIELDS:
        if fresh or name not in form:
            continue
        value = form.get(name)
        if name in checks:
            number = _number(form, name, *checks[name])
            if number is not None:
                tweaks[name] = int(number) if name in ("size", "words", "weight") else number
        elif name == "caps":
            tweaks[name] = value in ("true", "on", "1")
        elif name in ("text", "spoken", "edge"):
            if not re.match(r"^#[0-9a-fA-F]{6}$", value or ""):
                raise HTTPException(422, f"{name} must be a color like #ffffff.")
            tweaks[name] = value.lower()
        elif name == "font":
            if value not in {f.key for f in fonts.available()} and value not in fonts.BUNDLED:
                raise HTTPException(422, "Unknown font.")
            tweaks[name] = value
        elif name == "behind":
            if value not in ("outline", "box", "soft-box", "none"):
                raise HTTPException(422, "Unknown choice for what is behind the text.")
            tweaks[name] = value
        elif name == "highlight":
            if value not in ("color", "pill", "pop", "none"):
                raise HTTPException(422, "Unknown choice for the spoken word.")
            tweaks[name] = value
    if base_ref:
        base = resolve(base_ref, session) or CLASSIC
    else:
        base, _ = default_look(settings, session)
    defaults = base.model_dump()
    return base_ref or None, {k: v for k, v in tweaks.items() if defaults.get(k) != v}


def set_parts(form: Any, c: CandidateRow, settings: Settings) -> None:
    """Whether the clip has captions and a title, from sent values. The setting's own value is
    kept as no choice, so the clip goes on following the setting."""
    for name, default in (
        ("show_captions", settings.vertical.captions),
        ("show_title", settings.vertical.title),
    ):
        if name in form:
            on = form.get(name) == "true"
            setattr(c, name, None if on == default else on)


def _clip(session: Session, candidate_id: int) -> CandidateRow:
    c = session.get(CandidateRow, candidate_id)
    if c is None:
        raise not_found("Candidate")
    return c


def notes_response(
    request: Request, session: Session, c: CandidateRow, redraw_look: bool = False
) -> HTMLResponse:
    """The notes beside the preview: what may be wrong, and whether the made file is out of
    date. Sent back after each save instead of the whole card, so nothing being typed is lost."""
    try:
        words = caption_words(session, c)
    except (VerticalError, CaptionError):
        words = []
    done, changed = made_file(session, c, settings_of(request))
    framing = framing_of(c)
    soft = enlargement(*source_size(request, c.run.sermon), framing)
    context = {
        "c": c,
        "done": str(done) if done else None,
        "changed": changed,
        "soft": soft_note(soft),
        **look_context(request, session, c, words),
        "redraw_look": redraw_look,
    }
    response = templates.TemplateResponse(request, "partials/vertical_notes.html", context)
    response.headers["HX-Trigger"] = "clipfile"  # whether it can go to YouTube may differ now
    return response


@router.get("/candidates/{candidate_id}/preview.jpg")
def preview(request: Request, candidate_id: int) -> Response:
    """A still of the clip as it would be made with the values sent (saved values for the
    rest). Nothing is saved."""
    form = request.query_params
    with session_for(request) as session:
        c = _clip(session, candidate_id)
        try:
            clip = vertical_clip(session, c, settings_of(request))
        except (VerticalError, CaptionError) as exc:
            raise HTTPException(409, str(exc)) from None
        base_ref, tweaks = look_from(form, session, c, settings_of(request))
        base = resolve(base_ref, session) if base_ref else None
        if base is None:
            base, _ = default_look(settings_of(request), session)
        look, _ = look_for_words(
            base.tweaked(tweaks) if tweaks else base,
            [w.text for w in clip.words]
            + [clip.title, settings_of(request).vertical.end_card_line1]
            + [settings_of(request).vertical.end_card_line2],
        )
        clip = replace(clip, framing=framing_from(form, clip.framing), look=look)
        frame = source_still(request, c.run.sermon, clip.start + 0.5)
        set_parts(form, c, settings_of(request))
        own = settings_for(c, settings_of(request))
        session.rollback()  # nothing is kept
    picture = still(frame, clip, own.vertical)
    out = io.BytesIO()
    picture.save(out, "JPEG", quality=92, subsampling=0)  # full color detail: crisp captions
    return Response(out.getvalue(), media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@router.post("/candidates/{candidate_id}/framing", response_class=HTMLResponse)
async def save_framing(request: Request, candidate_id: int) -> HTMLResponse:
    form = await request.form()
    with session_for(request) as session:
        c = _clip(session, candidate_id)
        framing = framing_from(form, framing_of(c))
        with editing(session, candidate_id) as c:
            c.framing = framing.to_json()
            c.run.sermon.last_framing = c.framing  # the next clip starts here
        return notes_response(request, session, c)


@router.post("/candidates/{candidate_id}/look", response_class=HTMLResponse)
async def save_look_route(request: Request, candidate_id: int) -> HTMLResponse:
    form = await request.form()
    with session_for(request) as session:
        c = _clip(session, candidate_id)
        base_ref, tweaks = look_from(form, session, c, settings_of(request))
        fresh = "base" in form and (base_ref or None) != ((c.look or {}).get("base") or None)
        with editing(session, candidate_id) as c:
            c.look = {"base": base_ref, "tweaks": tweaks} if base_ref or tweaks else None
            set_parts(form, c, settings_of(request))
        return notes_response(request, session, c, redraw_look=fresh)


@router.post("/candidates/{candidate_id}/look/save-as", response_class=HTMLResponse)
def save_as(request: Request, candidate_id: int, name: str = Form("")) -> HTMLResponse:
    with session_for(request) as session:
        c = _clip(session, candidate_id)
        look, _ = look_of(c, settings_of(request), session)
        try:
            row = save_look(session, name, look)
        except LookError as exc:
            session.rollback()
            return card_response(request, session, c, str(exc))
        session.commit()
        with editing(session, candidate_id) as c:
            c.look = {"base": f"saved:{row.id}", "tweaks": {}}
        return card_response(request, session, c)


def draft_path(request: Request, c: CandidateRow) -> Path:
    return settings_of(request).paths.data_dir / "previews" / f"{c.id}.mp4"


def _draft_section(request: Request, candidate_id: int) -> HTMLResponse:
    with session_for(request) as session:
        c = _clip(session, candidate_id)
        context = {
            "c": c,
            "draft_job": request.app.state.jobs.find("draft", str(candidate_id)),
            "draft": draft_path(request, c).is_file(),
        }
    return templates.TemplateResponse(request, "partials/vertical_draft.html", context)


@router.post("/candidates/{candidate_id}/draft", response_class=HTMLResponse)
def make_draft(request: Request, candidate_id: int) -> HTMLResponse:
    """Make a small, quick version of the clip with the same code, to watch it move."""
    settings = settings_of(request)
    sessions = request.app.state.sessions
    with session_for(request) as session:
        dest = draft_path(request, _clip(session, candidate_id))

    def work(job: Job) -> None:
        ffmpeg = find_ffmpeg(settings)
        ffprobe = ffprobe_path(ffmpeg)
        job.message = "Making a draft…"
        with sessions() as session:
            c = session.get(CandidateRow, candidate_id)
            if c is None:
                raise RuntimeError("That clip was removed.")
            clip = vertical_clip(session, c, settings, ffmpeg, ffprobe)
            own = settings_for(c, settings)
            try:
                session.commit()  # keep a computed path for the real clip
            except StaleDataError:
                session.rollback()
                raise RuntimeError("That clip was removed.") from None
        render_vertical(ffmpeg, ffprobe, clip, own.vertical, dest, draft=True)
        job.message = "Draft ready."

    request.app.state.jobs.start("draft", str(candidate_id), work)
    return _draft_section(request, candidate_id)


@router.get("/candidates/{candidate_id}/draft", response_class=HTMLResponse)
def draft_section(request: Request, candidate_id: int) -> HTMLResponse:
    return _draft_section(request, candidate_id)


@router.get("/candidates/{candidate_id}/draft.mp4")
def draft_file(request: Request, candidate_id: int) -> FileResponse:
    with session_for(request) as session:
        path = draft_path(request, _clip(session, candidate_id))
    if not path.is_file():
        raise HTTPException(404, "No draft yet.")
    return FileResponse(path, media_type="video/mp4", headers={"Cache-Control": "no-store"})
