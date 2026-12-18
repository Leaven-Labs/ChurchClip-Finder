"""Approve, reject, undo, nudge, include the answer and reset: each returns the card."""

from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse

from churchclips.core.models import CandidateRow
from churchclips.review.service import ReviewError, decide, include_answer, nudge, reset
from churchclips.web.cards import card_response, refusal
from churchclips.web.routes.common import not_found, sentences_of_run, session_for, settings_of

router = APIRouter()


def _shown(start: int | None, end: int | None) -> tuple[int, int] | None:
    """The sentences the card showed, when the page sent them."""
    return (start, end) if start is not None and end is not None else None


@router.post("/candidates/{candidate_id}/decide", response_class=HTMLResponse)
def decide_route(
    request: Request,
    candidate_id: int,
    action: str = Form(...),
    reason: str = Form(""),
    note: str = Form(""),
    shown_start: int | None = Form(None),
    shown_end: int | None = Form(None),
) -> HTMLResponse:
    with session_for(request) as session:
        c = session.get(CandidateRow, candidate_id)
        if c is None:
            raise not_found("Candidate")
        try:
            decide(
                session,
                candidate_id,
                action,
                reason,
                note,
                sentences=sentences_of_run(session, c.run),
                clips=settings_of(request).clips,
                shown=_shown(shown_start, shown_end),
            )
        except ReviewError as exc:
            session.rollback()
            message = refusal(exc.problems) if exc.problems else str(exc)
            return card_response(request, session, c, message)
        return card_response(request, session, c, decided=True)


@router.post("/candidates/{candidate_id}/nudge", response_class=HTMLResponse)
def nudge_route(
    request: Request, candidate_id: int, edge: str = Form(...), delta: int = Form(...)
) -> HTMLResponse:
    with session_for(request) as session:
        c = session.get(CandidateRow, candidate_id)
        if c is None:
            raise not_found("Candidate")
        sentences = sentences_of_run(session, c.run)
        try:
            nudge(session, candidate_id, edge, delta, sentences, settings_of(request).clips)
        except ReviewError as exc:
            session.rollback()
            return card_response(request, session, c, str(exc))
        return card_response(request, session, c, decided=True)


@router.post("/candidates/{candidate_id}/include-answer", response_class=HTMLResponse)
def include_answer_route(
    request: Request,
    candidate_id: int,
    shown_start: int | None = Form(None),
    shown_end: int | None = Form(None),
) -> HTMLResponse:
    with session_for(request) as session:
        c = session.get(CandidateRow, candidate_id)
        if c is None:
            raise not_found("Candidate")
        sentences = sentences_of_run(session, c.run)
        try:
            include_answer(
                session,
                candidate_id,
                sentences,
                settings_of(request).clips,
                _shown(shown_start, shown_end),
            )
        except ReviewError as exc:
            session.rollback()
            return card_response(request, session, c, str(exc))
        return card_response(request, session, c, decided=True)


@router.post("/candidates/{candidate_id}/reset", response_class=HTMLResponse)
def reset_route(
    request: Request,
    candidate_id: int,
    shown_start: int | None = Form(None),
    shown_end: int | None = Form(None),
) -> HTMLResponse:
    with session_for(request) as session:
        c = session.get(CandidateRow, candidate_id)
        if c is None:
            raise not_found("Candidate")
        sentences = sentences_of_run(session, c.run)
        try:
            reset(
                session,
                candidate_id,
                sentences,
                settings_of(request).clips,
                _shown(shown_start, shown_end),
            )
        except ReviewError as exc:
            session.rollback()
            return card_response(request, session, c, str(exc))
        return card_response(request, session, c, decided=True)
