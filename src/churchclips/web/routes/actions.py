"""Approve, reject, undo and nudge: each returns the updated candidate card."""

from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse

from churchclips.core.models import CandidateRow
from churchclips.review.service import REJECT_REASONS, ReviewError, decide, nudge
from churchclips.web.app import templates
from churchclips.web.routes.common import not_found, sentences_of_run, session_for, settings_of

router = APIRouter()


def _card(
    request: Request,
    c: CandidateRow,
    error: str | None = None,
    session=None,
) -> HTMLResponse:
    from churchclips.web.routes.vertical import vertical_context

    vertical = (
        {c.id: vertical_context(request, session, c)}
        if session is not None and c.status == "approved"
        else {}
    )
    response = templates.TemplateResponse(
        request,
        "partials/candidate.html",
        {"c": c, "reasons": REJECT_REASONS, "error": error, "open": True, "vertical": vertical},
    )
    if error is None:
        response.headers["HX-Trigger"] = "decided"  # the export panel refreshes its count
    return response


@router.post("/candidates/{candidate_id}/decide", response_class=HTMLResponse)
def decide_route(
    request: Request,
    candidate_id: int,
    action: str = Form(...),
    reason: str = Form(""),
    note: str = Form(""),
) -> HTMLResponse:
    with session_for(request) as session:
        c = session.get(CandidateRow, candidate_id)
        if c is None:
            raise not_found("Candidate")
        try:
            decide(session, candidate_id, action, reason, note)
        except ReviewError as exc:
            session.rollback()
            return _card(request, c, str(exc), session)
        return _card(request, c, None, session)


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
            return _card(request, c, str(exc), session)
        return _card(request, c, None, session)
