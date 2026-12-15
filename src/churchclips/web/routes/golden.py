"""Marking the golden set: a person picks clips by watching, without the finder's
suggestions in view, so the picks stay independent (ROADMAP 5)."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import ValidationError
from sqlalchemy import select

from churchclips.core.models import Sermon
from churchclips.eval.golden import (
    GoldenClip,
    GoldenError,
    GoldenSermon,
    golden_for,
    load_golden_dir,
    save_golden,
)
from churchclips.export.cutlist import slug
from churchclips.web.app import templates
from churchclips.web.routes.common import not_found, session_for, settings_of

router = APIRouter()


def _folder(request: Request) -> Path:
    return settings_of(request).paths.golden_path


def _golden(request: Request, sermon: Sermon) -> GoldenSermon:
    """The sermon's golden file, or a new (unsaved) one with a readable local id."""
    found = golden_for(_folder(request), sermon.file_hash)
    if found is not None:
        return found
    taken = (
        {g.sermon for g in load_golden_dir(_folder(request))}
        if _folder(request).is_dir()
        else set()
    )
    base = slug(sermon.title, 50)
    sermon_id, n = base, 2
    while sermon_id in taken:
        sermon_id, n = f"{base}-{n}", n + 1
    return GoldenSermon(sermon=sermon_id, video_sha256=sermon.file_hash[:12])


def _path(request: Request, golden: GoldenSermon) -> Path:
    return golden.source or _folder(request) / f"{golden.sermon}.yaml"


def _list(request: Request, sermon: Sermon, golden: GoldenSermon, error: str | None = None):  # type: ignore[no-untyped-def]
    clips = sorted(golden.clips, key=lambda c: (c.start, c.end))
    lo, hi = settings_of(request).clips.min_seconds, settings_of(request).clips.max_seconds
    return templates.TemplateResponse(
        request,
        "partials/golden_clips.html",
        {"sermon": sermon, "clips": clips, "error": error, "lo": lo, "hi": hi,
         "path": _path(request, golden)},
    )  # fmt: skip


@router.get("/golden", response_class=HTMLResponse)
def golden_index(request: Request) -> HTMLResponse:
    with session_for(request) as session:
        rows = []
        for sermon in session.scalars(select(Sermon).order_by(Sermon.id.desc())):
            try:
                found = golden_for(_folder(request), sermon.file_hash)
            except GoldenError:
                found = None
            rows.append({"sermon": sermon, "clips": len(found.clips) if found else 0})
        return templates.TemplateResponse(
            request, "golden_index.html", {"rows": rows, "folder": _folder(request)}
        )


@router.get("/golden/{sermon_id}", response_class=HTMLResponse)
def golden_page(request: Request, sermon_id: int) -> HTMLResponse:
    with session_for(request) as session:
        sermon = session.get(Sermon, sermon_id)
        if sermon is None:
            raise not_found("Sermon")
        golden = _golden(request, sermon)
        lo, hi = settings_of(request).clips.min_seconds, settings_of(request).clips.max_seconds
        return templates.TemplateResponse(
            request,
            "golden.html",
            {
                "sermon": sermon,
                "clips": sorted(golden.clips, key=lambda c: (c.start, c.end)),
                "error": None,
                "lo": lo,
                "hi": hi,
                "path": _path(request, golden),
                "video_exists": Path(sermon.source_path).is_file(),
            },
        )


@router.get("/golden/{sermon_id}/sentences.json")
def golden_sentences(request: Request, sermon_id: int) -> JSONResponse:
    """The transcript's sentences with times, so the page can show what's being said."""
    with session_for(request) as session:
        sermon = session.get(Sermon, sermon_id)
        if sermon is None:
            raise not_found("Sermon")
        rows = sermon.transcripts[-1].sentences if sermon.transcripts else []
        return JSONResponse([[r.start, r.end, r.text] for r in rows])


@router.post("/golden/{sermon_id}/clips", response_class=HTMLResponse)
def add_clip(
    request: Request,
    sermon_id: int,
    start: str = Form(""),
    end: str = Form(""),
    note: str = Form(""),
) -> HTMLResponse:
    with session_for(request) as session:
        sermon = session.get(Sermon, sermon_id)
        if sermon is None:
            raise not_found("Sermon")
        golden = _golden(request, sermon)
        try:
            clip = GoldenClip.model_validate({"start": start, "end": end, "note": note.strip()})
        except ValidationError as exc:
            message = exc.errors()[0]["msg"].removeprefix("Value error, ")
            return _list(request, sermon, golden, f"Not saved: {message}")
        if sermon.duration_seconds and clip.end > sermon.duration_seconds + 0.5:
            return _list(request, sermon, golden, "Not saved: the clip ends after the sermon.")
        updated = golden.model_copy(update={"clips": [*golden.clips, clip]})
        save_golden(updated, _path(request, golden))
        return _list(request, sermon, _golden(request, sermon))


@router.post("/golden/{sermon_id}/clips/{index}/delete", response_class=HTMLResponse)
def delete_clip(request: Request, sermon_id: int, index: int) -> HTMLResponse:
    with session_for(request) as session:
        sermon = session.get(Sermon, sermon_id)
        if sermon is None:
            raise not_found("Sermon")
        golden = _golden(request, sermon)
        clips = sorted(golden.clips, key=lambda c: (c.start, c.end))
        if not 0 <= index < len(clips):
            return _list(request, sermon, golden, "That clip is no longer there.")
        del clips[index]
        save_golden(golden.model_copy(update={"clips": clips}), _path(request, golden))
        return _list(request, sermon, _golden(request, sermon))
