"""Get a cold read of a clip a person made or nudged, as a background job. The page shows
the progress and the result in the clip's own section, and never redraws the card."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse

from churchclips.core.models import CandidateRow
from churchclips.core.settings import Settings
from churchclips.review.reread import CHANGED, NOT_FOR_THIS, can_reread, prompts_for, reread
from churchclips.review.service import ClipGone, ReviewError
from churchclips.web.app import templates
from churchclips.web.cards import cards_for
from churchclips.web.jobs import MODEL_JOBS, Busy, Job, step
from churchclips.web.routes.common import not_found, sentences_of_run, session_for

router = APIRouter()

WORKING = "Reading the clip as a first-time listener…"
SEARCHING = "Wait for the search to finish, then try again."
READING = "Another clip is being read. Try again in a moment."


class NoModelError(RuntimeError):
    """No model is set up to read the clip."""


def read_clip(settings: Settings, sessions, candidate_id: int, job: Job) -> None:  # type: ignore[no-untyped-def]
    """The job: read the clip and keep the result. The provider is closed afterwards, also
    after an error."""
    from churchclips.llm import LLMError, get_provider

    step(job, WORKING)
    try:
        provider = get_provider(settings)
    except LLMError as exc:
        job.needs_model = True
        raise NoModelError(f"No model is ready to read the clip: {exc}") from None
    try:
        prompts = prompts_for(settings)
        with sessions() as session:
            c = session.get(CandidateRow, candidate_id)
            if c is None:
                raise ClipGone(candidate_id)
            sentences = sentences_of_run(session, c.run)
            current = reread(session, candidate_id, provider, prompts, sentences)
    except ClipGone:
        raise RuntimeError("That clip was removed while it was being read.") from None
    except ReviewError as exc:
        raise RuntimeError(str(exc)) from None
    finally:
        close = getattr(provider, "close", None)
        if callable(close):
            close()
    if not current:
        raise RuntimeError(CHANGED)


def _section(
    request: Request, candidate_id: int, job: Job | None = None, notice: str | None = None
) -> HTMLResponse:
    """The clip's cold read section, as the database has it now. ``job`` is shown while it
    runs or when it failed."""
    with session_for(request) as session:
        c = session.get(CandidateRow, candidate_id)
        if c is None:
            raise not_found("Candidate")
        if not can_reread(c):
            raise HTTPException(status_code=409, detail=NOT_FOR_THIS)
        card = cards_for(request, session, [c])[c.id]
        shown = job if job is not None and job.status in ("running", "failed") else None
        return templates.TemplateResponse(
            request,
            "partials/reread.html",
            {"c": c, "card": card, "reread_job": shown, "notice": notice},
        )


@router.get("/candidates/{candidate_id}/cold-read", response_class=HTMLResponse)
def cold_read_progress(request: Request, candidate_id: int) -> HTMLResponse:
    """What the section polls while the clip is being read, and shows how it ended."""
    return _section(
        request, candidate_id, request.app.state.jobs.find("coldread", str(candidate_id))
    )


@router.post("/candidates/{candidate_id}/cold-read", response_class=HTMLResponse)
def cold_read(request: Request, candidate_id: int) -> HTMLResponse:
    """Start reading the clip with the model and prompts in Settings. One model job runs at
    a time: a search, an added sermon, or another clip's read."""
    app = request.app
    with session_for(request) as session:
        c = session.get(CandidateRow, candidate_id)
        if c is None:
            raise not_found("Candidate")
        if not can_reread(c):
            raise HTTPException(status_code=409, detail=NOT_FOR_THIS)
    settings, sessions = app.state.settings, app.state.sessions

    def work(job: Job) -> None:
        read_clip(settings, sessions, candidate_id, job)

    try:
        job = app.state.jobs.start("coldread", str(candidate_id), work, unless_running=MODEL_JOBS)
    except Busy as busy:
        notice = READING if busy.other.kind == "coldread" else SEARCHING
        return _section(request, candidate_id, notice=notice)
    return _section(request, candidate_id, job)
