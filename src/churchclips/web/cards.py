"""What each candidate card on the review page shows, worked out once per request."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from fastapi import Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from churchclips.core.models import CandidateRow, Run
from churchclips.finder.validators import OVERRIDABLE, Problem
from churchclips.review.service import REJECT_REASONS, problems_now, sermon_map_of
from churchclips.web.app import templates
from churchclips.web.routes.common import approved_of_sermon, sentences_of_run, settings_of


@dataclass
class Card:
    problems: list[Problem]
    blocked: bool  # a problem a person may not accept: a missing answer or a bad range
    vertical: dict[str, Any] | None


def cards_for(
    request: Request, session: Session, candidates: Iterable[CandidateRow]
) -> dict[int, Card]:
    """A card for each candidate, by candidate id. Each run's sentences and sermon map are
    loaded once, and approved clips get their place among the whole sermon's approved clips,
    which is the file number the render job gives them."""
    from churchclips.web.routes.vertical import vertical_context

    clips = settings_of(request).clips
    by_run: dict[int, list[CandidateRow]] = {}
    for c in candidates:
        by_run.setdefault(c.run_id, []).append(c)
    cards: dict[int, Card] = {}
    numbers_by_sermon: dict[int, dict[int, int]] = {}  # file numbers, once per sermon
    for group in by_run.values():
        run: Run = group[0].run
        sentences = sentences_of_run(session, run)
        sermon_map = sermon_map_of(run)
        if run.sermon_id not in numbers_by_sermon:
            clips_of_sermon = approved_of_sermon(session, run.sermon_id)[1]
            numbers_by_sermon[run.sermon_id] = {
                a.id: n for n, a in enumerate(clips_of_sermon, start=1)
            }
        numbers = numbers_by_sermon[run.sermon_id]
        for c in group:
            found = problems_now(c, sentences, clips, sermon_map)
            cards[c.id] = Card(
                problems=found,
                blocked=any(p.code not in OVERRIDABLE for p in found),
                vertical=(
                    vertical_context(request, session, c, numbers.get(c.id))
                    if c.status == "approved"
                    else None
                ),
            )
    return cards


def card_response(
    request: Request,
    session: Session,
    c: CandidateRow,
    error: str | None = None,
    decided: bool = False,
) -> HTMLResponse:
    """The card. ``decided`` is for decisions and nudges, which change the approved count."""
    response = templates.TemplateResponse(
        request,
        "partials/candidate.html",
        {
            "c": c,
            "cards": cards_for(request, session, [c]),
            "reasons": REJECT_REASONS,
            "error": error,
            "open": True,
        },
    )
    if decided and error is None:
        response.headers["HX-Trigger"] = "decided"  # the export panel refreshes its count
    return response
