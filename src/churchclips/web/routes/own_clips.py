"""Make a clip from sentences a person picks in the transcript, and remove one again."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import APIRouter, Form, Query, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from churchclips.core.models import CandidateRow, Sermon
from churchclips.review.own_clips import check_selection, finished_run, make_clip, remove_clip
from churchclips.review.service import REJECT_REASONS, ReviewError
from churchclips.segment import Sentence, format_timecode
from churchclips.web.app import templates
from churchclips.web.cards import card_response, cards_for, clock_length, plain_reason
from churchclips.web.routes.common import (
    has_player,
    not_found,
    sentences_of_run,
    session_for,
    settings_of,
)

router = APIRouter()

PARAGRAPH_PAUSE = 1.0  # seconds
PARAGRAPH_SENTENCES = 8
LARGEST_ID = 2**63 - 1  # what SQLite can look up


@dataclass
class Paragraph:
    time: str
    """When it starts, as ``HH:MM:SS``."""
    sentences: list[tuple[int, str]]
    """Each sentence's number, which is its place in the transcript, and its text."""


def paragraphs(sentences: list[Sentence]) -> list[Paragraph]:
    """The transcript in paragraphs that are easy to read: a new one starts after a pause of
    a second or more, or after eight sentences."""
    out: list[Paragraph] = []
    for n, s in enumerate(sentences):
        paused = round(s.pause_before, 3) >= PARAGRAPH_PAUSE
        if not out or paused or len(out[-1].sentences) == PARAGRAPH_SENTENCES:
            out.append(Paragraph(format_timecode(int(s.start))[:8], []))
        out[-1].sentences.append((n, s.text))
    return out


def _sermon(session: Session, sermon_id: int) -> Sermon:
    sermon = session.get(Sermon, sermon_id)
    if sermon is None:
        raise not_found("Sermon")
    return sermon


@router.get("/sermons/{sermon_id}/clip-maker", response_class=HTMLResponse)
def open_clip_maker(request: Request, sermon_id: int) -> HTMLResponse:
    """The newest finished run's transcript, to pick from."""
    with session_for(request) as session:
        sermon = _sermon(session, sermon_id)
        context: dict[str, Any] = {"sermon": sermon, "paragraphs": None}
        try:
            run = finished_run(session, sermon_id)
        except ReviewError:
            context["find_first"] = True
        else:
            context["run_id"] = run.id
            context["paragraphs"] = paragraphs(sentences_of_run(session, run))
        return templates.TemplateResponse(request, "partials/clip_maker.html", context)


@router.get("/sermons/{sermon_id}/clip-maker/check", response_class=HTMLResponse)
def check_route(
    request: Request,
    sermon_id: int,
    run: Annotated[int, Query(le=LARGEST_ID)],
    start: int,
    end: int,
) -> HTMLResponse:
    """The picked sentences' length and problems, and Play. Stores nothing."""
    with session_for(request) as session:
        sermon = _sermon(session, sermon_id)
        context: dict[str, Any] = {}
        try:
            shown = finished_run(session, sermon_id, run)
            picked = check_selection(
                shown, start, end, sentences_of_run(session, shown), settings_of(request).clips
            )
        except ReviewError as exc:
            context["problem"] = str(exc)
        else:
            context = {
                "picked": picked,
                "length": clock_length(picked.end_time - picked.start_time),
                "reasons": [(plain_reason(p), p.message) for p in picked.problems],
                "no_answer": any(p.code == "unanswered_setup" for p in picked.problems),
                "playable": has_player(sermon),
            }
        return templates.TemplateResponse(request, "partials/clip_check.html", context)


@router.post("/sermons/{sermon_id}/clip-maker", response_class=HTMLResponse)
def make_route(
    request: Request,
    sermon_id: int,
    run: Annotated[int, Form(le=LARGEST_ID)],
    start: Annotated[int, Form()],
    end: Annotated[int, Form()],
    title: Annotated[str, Form()] = "",
    here: Annotated[str, Form()] = "",
) -> HTMLResponse:
    """Make the clip, on the run whose transcript the person saw. The answer is the part of
    the picker under the transcript, and the card for the top of the list: always for a new
    clip, else only if the page doesn't have it. ``here`` is the cards it has: a clip made in
    another tab isn't among them."""
    with session_for(request) as session:
        sermon = _sermon(session, sermon_id)
        context: dict[str, Any] = {"sermon": sermon, "run_id": run, "paragraphs": None}
        try:
            shown = finished_run(session, sermon_id, run)
            clip, new = make_clip(
                session,
                shown,
                start,
                end,
                title,
                sentences_of_run(session, shown),
                settings_of(request).clips,
            )
        except ReviewError as exc:  # what the person picked and typed stays
            context |= {"problem": str(exc), "start": start, "end": end, "title": title}
        else:
            context["made" if new else "already"] = clip
            if new or f"cand-{clip.id}" not in here.split():
                cards = cards_for(request, session, [clip])
                context |= {"card_of": clip, "cards": cards, "reasons": REJECT_REASONS}
        return templates.TemplateResponse(request, "partials/clip_maker.html", context)


@router.post("/candidates/{candidate_id}/remove", response_class=HTMLResponse)
def remove_route(request: Request, candidate_id: int) -> HTMLResponse:
    """Nothing, which takes the card's place on the page. A finder's clip stays, with why."""
    with session_for(request) as session:
        c = session.get(CandidateRow, candidate_id)
        if c is None:
            raise not_found("Candidate")
        try:
            remove_clip(session, candidate_id)
        except ReviewError as exc:
            response = card_response(request, session, c, str(exc))
            response.headers["HX-Retarget"] = f"#cand-{candidate_id}"
            return response
    return HTMLResponse("", headers={"HX-Trigger": "decided"})
