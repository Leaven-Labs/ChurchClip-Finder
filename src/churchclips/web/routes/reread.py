"""Get a cold read of a clip a person made or nudged, as a background job. The page shows
the progress and the result in the clip's own section, and never redraws the card."""

from __future__ import annotations

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse

from churchclips.core.models import CandidateRow
from churchclips.core.settings import Settings
from churchclips.review.reread import CHANGED, NOT_FOR_THIS, can_reread, prompts_for, reread
from churchclips.review.service import ClipGone, ReviewError
from churchclips.web.app import templates
from churchclips.web.cards import reading_of
from churchclips.web.jobs import MODEL_JOBS, Busy, Job, step
from churchclips.web.routes.common import (
    NoModelError,
    model_problem,
    not_found,
    sentences_of_run,
    session_for,
)

router = APIRouter()

WORKING = "Reading the clip as a first-time listener…"
CHANGED_MODEL = "The model in Settings changed. Press again to use it."
SEARCHING = "Wait for the search to finish, then try again."
READING = "Another clip is being read. Try again in a moment."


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
    except LLMError as exc:  # no sign-in or no server shows only at the first call
        job.needs_model = model_problem(str(exc))
        raise
    finally:
        close = getattr(provider, "close", None)
        if callable(close):
            close()
    if not current:
        raise RuntimeError(CHANGED)


def _section(
    request: Request, candidate_id: int, *, notice: str | None = None, show_job: bool = True
) -> HTMLResponse:
    """The clip's cold read section, as the database has it now. Only the clip's row is read,
    because a running read is polled every second. A clip that can no longer be read, or is
    gone, gets an empty section, which ends the polling."""
    with session_for(request) as session:
        c = session.get(CandidateRow, candidate_id)
        reading = reading_of(request, c, show_job=show_job) if c is not None else None
        if c is None:
            return HTMLResponse(f'<div id="reread-{candidate_id}"></div>')
        return templates.TemplateResponse(
            request,
            "partials/reread.html",
            {"c": c, "reading": reading, "notice": notice},
        )


@router.get("/candidates/{candidate_id}/cold-read", response_class=HTMLResponse)
def cold_read_progress(request: Request, candidate_id: int) -> HTMLResponse:
    """What the section polls while the clip is being read, and shows how it ended."""
    return _section(request, candidate_id)


@router.post("/candidates/{candidate_id}/cold-read", response_class=HTMLResponse)
def cold_read(
    request: Request, candidate_id: int, provider: str | None = Form(None)
) -> HTMLResponse:
    """Start reading the clip with the model and prompts in Settings. It waits its turn: it
    won't start while a search, an added sermon or another read is running. If Settings
    changed the model since the page was drawn (``provider`` is what the page showed), nothing
    starts and the section is drawn again with the notice that fits."""
    app = request.app
    with session_for(request) as session:
        c = session.get(CandidateRow, candidate_id)
        if c is None:
            raise not_found("Candidate")
        if not can_reread(c):
            raise HTTPException(status_code=409, detail=NOT_FOR_THIS)
    settings, sessions = app.state.settings, app.state.sessions
    if provider is not None and provider != settings.llm.provider:
        return _section(request, candidate_id, notice=CHANGED_MODEL, show_job=False)

    def work(job: Job) -> None:
        read_clip(settings, sessions, candidate_id, job)

    try:
        app.state.jobs.start("coldread", str(candidate_id), work, unless_running=MODEL_JOBS)
    except Busy as busy:
        notice = READING if busy.other.kind == "coldread" else SEARCHING
        return _section(request, candidate_id, notice=notice, show_job=False)
    return _section(request, candidate_id)
