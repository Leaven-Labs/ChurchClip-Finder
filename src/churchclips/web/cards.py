"""What each candidate card on the review page shows, worked out once per request."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, tzinfo
from typing import Any

from fastapi import Request
from fastapi.responses import HTMLResponse
from sqlalchemy import inspect
from sqlalchemy.exc import InvalidRequestError
from sqlalchemy.orm import Session

from churchclips.builtin.catalog import load_catalog
from churchclips.core.models import CandidateRow, Run, Transcript
from churchclips.finder.validators import OVERRIDABLE, Problem
from churchclips.review.reread import can_reread, reread_of
from churchclips.review.service import (
    REJECT_REASONS,
    ClipGone,
    advice,
    length_with_answers,
    problems_now,
    sermon_map_of,
)
from churchclips.segment import Sentence
from churchclips.vertical.service import settings_for
from churchclips.web.app import templates
from churchclips.web.jobs import Job
from churchclips.web.routes.common import sentences_of_run, settings_of


def clock_length(seconds: float) -> str:
    """A length for people: ``47.1 s`` under a minute, ``2:37`` from a minute up."""
    if round(seconds, 1) < 60:
        return f"{seconds:.1f} s"
    return f"{round(seconds) // 60}:{round(seconds) % 60:02d}"


def _limit(seconds: float) -> str:
    return f"{seconds:g} s" if round(seconds, 1) < 60 else clock_length(seconds)


def _length_against(length: float, limit: float) -> str:
    """The length, with more digits when the usual wording would read the same as the limit:
    tenths from a minute up, hundredths just under it."""
    said = clock_length(length)
    if said == _limit(limit) and length != limit and round(length, 1) >= 60:
        if length < 60:
            return f"{min(round(length, 2), 59.99):.2f} s"
        return f"{int(length // 60)}:{length % 60:04.1f}"
    return said


def plain_reason(p: Problem) -> str:
    """A problem in plain words. The stored message, with its sentence numbers, stays the
    record; the pages put it in a tooltip."""
    if p.code == "too_short" and p.length is not None and p.limit is not None:
        said = _length_against(p.length, p.limit)
        return f"Too short: {said}, and your shortest is {_limit(p.limit)}"
    if p.code == "too_long" and p.length is not None and p.limit is not None:
        return (
            f"Too long: {_length_against(p.length, p.limit)}, and your longest is {_limit(p.limit)}"
        )
    detail = p.detail.removesuffix(".")  # the sentence around it supplies its own period
    if p.code == "excluded":
        return f"Includes a part marked not to clip: {detail}"
    if p.code == "unanswered_setup":
        return f"Raises something without the pastor's whole answer: {detail}"
    if p.code == "range":
        return "The model pointed to sentences that aren't in this sermon"
    return p.message


def refusal(found: list[Problem]) -> str:
    """Why a clip can't be approved, in plain words, and what to do about it."""
    what = "; ".join(plain_reason(p) for p in found)
    return f"Can't approve: {what}. {advice(found)}".rstrip()


def run_label(run: Run) -> str:
    """The model that made a run: the catalog's name for a built-in model, else its id."""
    if run.provider == "builtin":
        entry = load_catalog().model(run.model)
        if entry is not None:
            return entry.name
    return run.model


def local_time(when: datetime, zone: tzinfo | None = None) -> datetime:
    """A stored time in the computer's zone (or ``zone``). The database hands back times
    without a zone; they are UTC."""
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return when.astimezone(zone)


def run_when(run: Run) -> str:
    when = local_time(run.created_at)
    return f"{when:%b} {when.day}, {when.year} at {when:%H:%M}"


def word_times(
    text: str, words: Sequence[dict[str, Any]], sentences: Sequence[Sentence], first: int, last: int
) -> str | None:
    """When each word of ``text`` is spoken, in seconds of the video, for lighting the words
    as a clip plays: one time per word as shown. None unless the transcript's words for
    sentences first..last are exactly the words of ``text``."""
    if not 0 <= first <= last < len(sentences):
        return None
    shown: list[str] = []
    starts: list[float] = []
    for s in sentences[first : last + 1]:
        for i in range(s.first_word, s.last_word + 1):
            if i >= len(words):
                return None
            piece = words[i]["text"]
            # A piece without a space before it (a period, say) belongs to the word before.
            if i == s.first_word or piece[:1].isspace():
                shown.append(piece.strip())
                starts.append(float(words[i]["start"]))
            else:
                shown[-1] += piece.rstrip()
    if shown != text.split():
        return None
    return " ".join(f"{t:.2f}" for t in starts)


templates.env.globals["run_label"] = run_label
templates.env.globals["run_when"] = run_when
templates.env.filters["local"] = local_time


@dataclass
class Reason:
    text: str
    title: str
    """The technical wording, for a tooltip."""


@dataclass
class Reading:
    """What the cold read section of a clip shows. Worked out from the clip row, the jobs and
    the setting alone, so the section can be answered every second while a read runs."""

    reread: dict[str, Any] | None
    """The cold read made for the clip's current words, if there is one."""
    job: Job | None
    """The read being made, or the last one if it failed and the clip has no read now."""
    claude: bool
    """Settings use Claude, so text goes to Anthropic. From the setting only: cards are
    drawn often, and a status check can take seconds."""
    provider: str = ""
    """The provider the section was drawn for. The button sends it back, so a read is not
    started with another model than the notice beside it named."""


@dataclass
class Card:
    problems: list[Problem]
    blocked: bool  # a problem a person may not accept: a missing answer or a bad range
    vertical: dict[str, Any] | None
    upload: dict[str, Any] | None
    """The last video sent from a clip that isn't approved now; an approved one shows it with
    its share-ready file. A video on its way must stay in view, with its Cancel."""
    reasons: list[Reason]
    """One for each problem, in the same order."""
    notices: list[Reason]
    """The reasons to show on the card: see ``_worth_showing``."""
    accepted: list[str]
    """What an approved-anyway clip accepted, in plain words where it can be."""
    answer_length: str | None
    """What Include the answer would make the clip, when it is offered."""
    times: str | None = None
    """When each word shown is spoken: see ``word_times``."""
    parts: dict[str, bool] | None = None
    """Whether the share-ready clip will have captions and a title, to choose while the clip is
    still being reviewed; an approved one has the same choice beside its look."""
    reading: Reading | None = None
    """The cold read section; none for a clip that can't be read."""


def _worth_showing(c: CandidateRow, p: Problem) -> bool:
    """A missing answer or a bad range always shows. What a person accepted is said in its own
    line, and an approved clip isn't marked for its length when the limits changed later."""
    if p.code not in OVERRIDABLE:
        return True
    if c.override:
        return False
    return not (c.status == "approved" and p.code in ("too_short", "too_long"))


def reading_of(request: Request, c: CandidateRow, *, show_job: bool = True) -> Reading | None:
    """The cold read section for a clip, or None when it can't be read. A job shows while it
    runs, and after it failed until another starts or the clip's own read fits again."""
    if not can_reread(c):
        return None
    shown = reread_of(c)
    job = request.app.state.jobs.find("coldread", str(c.id)) if show_job else None
    if job is not None and not (job.status == "running" or (job.status == "failed" and not shown)):
        job = None
    provider = settings_of(request).llm.provider
    return Reading(shown, job, provider == "anthropic", provider)


def cards_for(
    request: Request, session: Session, candidates: Iterable[CandidateRow]
) -> dict[int, Card]:
    """A card for each candidate, by candidate id. Each run's sentences and sermon map are
    loaded once."""
    from churchclips.web.routes.vertical import vertical_context
    from churchclips.web.routes.youtube import latest, upload_context

    clips = settings_of(request).clips
    by_run: dict[int, list[CandidateRow]] = {}
    for c in candidates:
        by_run.setdefault(c.run_id, []).append(c)
    cards: dict[int, Card] = {}
    for group in by_run.values():
        run: Run = group[0].run
        sentences = sentences_of_run(session, run)
        sermon_map = sermon_map_of(run)
        transcript = session.get(Transcript, run.transcript_id)
        words = transcript.words if transcript else []
        for c in group:
            found = problems_now(c, sentences, clips, sermon_map)
            plain = {p.message: plain_reason(p) for p in found}
            reasons = [Reason(plain_reason(p), p.message) for p in found]
            own = settings_for(c, settings_of(request)).vertical
            answer = None
            if any(p.code == "unanswered_setup" for p in found):
                seconds = length_with_answers(c, sentences, sermon_map)
                answer = clock_length(seconds) if seconds is not None else None
            cards[c.id] = Card(
                problems=found,
                blocked=any(p.code not in OVERRIDABLE for p in found),
                vertical=(
                    vertical_context(request, session, c)
                    if c.status == "approved" and c.start_time is not None
                    else None
                ),
                upload=(
                    upload_context(request, sent)
                    if c.status != "approved" and (sent := latest(session, c.id))
                    else None
                ),
                reasons=reasons,
                notices=[r for r, p in zip(reasons, found, strict=True) if _worth_showing(c, p)],
                accepted=[plain.get(o["message"], o["message"]) for o in c.override or []],
                answer_length=answer,
                times=word_times(
                    c.text,
                    words,
                    sentences,
                    c.start_index if c.edited_start_index is None else c.edited_start_index,
                    c.end_index if c.edited_end_index is None else c.edited_end_index,
                ),
                parts=(
                    {"captions": own.captions, "title": own.title}
                    if c.status == "proposed" and c.start_time is not None
                    else None
                ),
                reading=reading_of(request, c),
            )
    return cards


def card_response(
    request: Request,
    session: Session,
    c: CandidateRow,
    error: str | None = None,
    decided: bool = False,
) -> HTMLResponse:
    """The card, as the database has the clip now: another request may have changed it since
    it was loaded. ``decided`` is for decisions and nudges, which change the approved count."""
    (clip_id,) = inspect(c).identity  # c.id can need the row, which may be gone
    try:
        session.refresh(c)
    except InvalidRequestError:  # no row to read again
        raise ClipGone(clip_id) from None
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
