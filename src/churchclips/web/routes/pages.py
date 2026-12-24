"""The sermon list and the review page."""

from __future__ import annotations

import re
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import select

from churchclips.core.models import Run, Sermon
from churchclips.export.render import probe_codec
from churchclips.ingest import AudioError, find_ffmpeg
from churchclips.review.board import approved_clips, build_board
from churchclips.review.service import REJECT_REASONS, sermon_map_of
from churchclips.review.story import story
from churchclips.web.app import templates
from churchclips.web.cards import cards_for
from churchclips.web.model_choices import cost_phrase
from churchclips.web.model_status import status as model_status
from churchclips.web.routes.common import (
    approved_of_sermon,
    ffprobe_path,
    has_player,
    learning_of,
    not_found,
    session_for,
    settings_of,
)
from churchclips.web.routes.youtube import sermon_card
from churchclips.youtube.service import BUSY, active

router = APIRouter()


@router.get("/sermons", response_class=HTMLResponse)
def sermons(request: Request) -> HTMLResponse:
    with session_for(request) as session:
        rows = []
        for sermon in session.scalars(select(Sermon).order_by(Sermon.id.desc())):
            board = build_board(session, sermon.id)
            rows.append(
                {
                    "sermon": sermon,
                    "run": board.run,
                    "shown": len(board.moments),
                    "approved": len(approved_clips(board)),
                    "video": Path(sermon.source_path).is_file(),
                }
            )
        current = settings_of(request)
        return templates.TemplateResponse(
            request,
            "sermons.html",
            {
                "rows": rows,
                "learning": learning_of(current),
                "config_file": current.config_file,
            },
        )


def _codec(request: Request, sermon: Sermon) -> str | None:
    """Read the video codec once, the first time the sermon is reviewed."""
    if sermon.video_codec is None and Path(sermon.source_path).is_file():
        try:
            ffprobe = ffprobe_path(find_ffmpeg(settings_of(request)))
            sermon.video_codec = probe_codec(ffprobe, Path(sermon.source_path)) or "unknown"
        except (AudioError, OSError):
            return None
    return sermon.video_codec


@router.get("/sermons/{sermon_id}", response_class=HTMLResponse)
def review(request: Request, sermon_id: int, run: str | None = None) -> HTMLResponse:
    """The sermon's clips from all its finished runs, or from one run when ``run`` names it.
    The filter sends an empty value for all runs."""
    with session_for(request) as session:
        try:
            board = build_board(
                session, sermon_id, int(run) if run and re.fullmatch(r"[0-9]+", run) else None
            )
        except LookupError:
            raise not_found("Sermon") from None
        sermon = board.sermon
        codec = _codec(request, sermon)
        session.commit()
        video_exists = Path(sermon.source_path).is_file()
        needs_proxy = video_exists and not has_player(sermon)
        jobs = request.app.state.jobs
        shown = [c for m in board.moments for c in (m.lead, *m.others)]
        cards = cards_for(
            request, session, [*shown, *board.worth_a_look, *board.needs_a_fix, *board.unusable]
        )  # the unusable clips show no card, only their reasons
        approved = (
            len(approved_of_sermon(session, sermon_id)[1])
            if board.only
            else len(approved_clips(board))
        )
        model = model_status(settings_of(request))
        context = {
            "board": board,
            "sermon": sermon,
            "full": sermon_card(request, session, sermon),
            "reveal": bool(board.run and not board.only and jobs.first_look(board.run.id)),
            "finished": [r for r in board.runs if r.status == "succeeded"],
            "big_idea": sermon_map_of(board.run).big_idea if board.run else None,
            "video_exists": video_exists,
            "needs_proxy": needs_proxy,
            "codec": codec,
            "reasons": REJECT_REASONS,
            "cards": cards,
            "proxy_job": jobs.find("proxy", str(sermon.id)),
            "find_job": jobs.find("find", str(sermon.id)),
            "model_label": model.label,
            "model_provider": model.provider,
            "export_job": jobs.find("export", str(sermon.id)),
            "learned_from": (board.run.settings or {}).get("examples") if board.run else None,
            "learning": settings_of(request).finder.learn_from_decisions,
            "approved": approved,
            "story": story(session, board.run, settings_of(request).paths.data_dir)
            if board.run
            else [],
            "cost": cost_phrase(board.run.estimated_cost)
            if board.run and board.run.estimated_cost
            else None,
        }
        return templates.TemplateResponse(request, "review.html", context)


@router.post("/sermons/{sermon_id}/remove", response_class=HTMLResponse)
def remove_sermon(request: Request, sermon_id: int) -> HTMLResponse:
    """Take a sermon out of the app: its transcript, clips and decisions, and the app's own
    copies (audio, preview, stills). The video and any exported clips are left alone."""
    settings = settings_of(request)
    with session_for(request) as session:
        sermon = session.get(Sermon, sermon_id)
        if sermon is None:
            raise not_found("Sermon")
        if active(session, sermon_id=sermon_id):
            raise HTTPException(409, BUSY)
        own_files = [Path(p) for p in (sermon.audio_path, sermon.proxy_path) if p]
        frames = settings.paths.data_dir / "frames"
        own_files += list(frames.glob(f"{sermon.file_hash[:16]}-*.jpg")) if frames.is_dir() else []
        for run in session.scalars(select(Run).where(Run.sermon_id == sermon_id)):
            session.delete(run)
        session.flush()
        session.delete(sermon)
        session.commit()
    data_dir = settings.paths.data_dir.resolve()
    for f in own_files:
        try:
            if f.resolve().is_relative_to(data_dir):  # only ever the app's own copies
                f.unlink(missing_ok=True)
        except OSError:
            pass
    return HTMLResponse("", headers={"HX-Redirect": "/sermons"})


def changelog_html(text: str) -> str:
    """The changelog's few kinds of line (headings, list items, **bold**), as HTML."""
    from html import escape

    out, in_list = [], False
    for raw in text.splitlines():
        line = escape(raw.rstrip())
        line = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", line)
        if line.startswith("- "):
            if not in_list:
                out.append("<ul>")
                in_list = True
            out.append(f"<li>{line[2:]}</li>")
            continue
        if in_list:
            out.append("</ul>")
            in_list = False
        if line.startswith("## "):
            out.append(f"<h2>{line[3:]}</h2>")
        elif line.startswith("# "):
            continue  # the page has its own title
        elif line:
            out.append(f"<p>{line}</p>")
    if in_list:
        out.append("</ul>")
    return "\n".join(out)


@router.get("/whats-new", response_class=HTMLResponse)
def whats_new(request: Request) -> HTMLResponse:
    text = (Path(__file__).resolve().parents[2] / "CHANGELOG.md").read_text(encoding="utf-8")
    return templates.TemplateResponse(
        request, "whats_new.html", {"changelog": changelog_html(text)}
    )
