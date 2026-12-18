"""Shared helpers for the review routes."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from fastapi import HTTPException, Request
from sqlalchemy.orm import Session

from churchclips.core.models import CandidateRow, Run, Sermon, Transcript
from churchclips.core.models import Sentence as SentenceRow
from churchclips.core.settings import Settings
from churchclips.export.render import BROWSER_CODECS
from churchclips.review.board import approved_clips, build_board
from churchclips.segment import Sentence


class NoModelError(RuntimeError):
    """No model is set up for a job that needs one (a transcript, if any, is kept)."""


def learning_of(settings: Settings) -> dict[str, object]:
    """What the pages say about learning from decisions, from the saved settings. Past clips
    are sent off this computer only when learning is on and Claude is the model."""
    finder = settings.finder
    return {
        "on": finder.learn_from_decisions,
        "approved": finder.examples_approved,
        "rejected": finder.examples_rejected,
        "sent": finder.learn_from_decisions and settings.llm.provider == "anthropic",
    }


def settings_of(request: Request) -> Settings:
    return request.app.state.settings


@contextmanager
def session_for(request: Request) -> Iterator[Session]:
    with request.app.state.sessions() as session:
        yield session


def sentences_of_run(session: Session, run: Run) -> list[Sentence]:
    transcript = session.get(Transcript, run.transcript_id)
    rows: list[SentenceRow] = transcript.sentences if transcript else []
    return [
        Sentence(
            r.index, r.start, r.end, r.text, r.pause_before, r.pause_after,
            r.first_word, r.last_word,
        )
        for r in rows
    ]  # fmt: skip


def ffprobe_path(ffmpeg: Path) -> Path:
    name = "ffprobe.exe" if ffmpeg.suffix == ".exe" else "ffprobe"
    return ffmpeg.with_name(name)


def has_player(sermon: Sermon) -> bool:
    """Whether the review page can play this sermon: the video is there, and a browser can
    play it or the app's preview copy of it."""
    if not Path(sermon.source_path).is_file():
        return False
    return sermon.video_codec in BROWSER_CODECS or bool(
        sermon.proxy_path and Path(sermon.proxy_path).is_file()
    )


def not_found(what: str) -> HTTPException:
    return HTTPException(status_code=404, detail=f"{what} not found")


def approved_of_sermon(session: Session, sermon_id: int) -> tuple[Sermon, list[CandidateRow]]:
    """The sermon and every approved clip of its finished runs, in sermon order. A clip's
    file number is its place in this list, everywhere."""
    try:
        board = build_board(session, sermon_id)
    except LookupError:
        raise not_found("Sermon") from None
    return board.sermon, approved_clips(board)


def model_problem(error: str) -> bool:
    """Does this error mean the model itself isn't set up or reachable?"""
    words = (
        "credentials",
        "sign in",
        "couldn't be reached",
        "not installed",
        "no model",
        "api key",
    )
    return any(w in error.lower() for w in words)
