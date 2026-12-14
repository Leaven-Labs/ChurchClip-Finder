"""Shared helpers for the review routes."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from fastapi import HTTPException, Request
from sqlalchemy.orm import Session

from churchclips.core.models import Run, Transcript
from churchclips.core.models import Sentence as SentenceRow
from churchclips.core.settings import Settings
from churchclips.segment import Sentence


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


def not_found(what: str) -> HTTPException:
    return HTTPException(status_code=404, detail=f"{what} not found")
