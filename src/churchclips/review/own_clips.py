"""A clip a person makes from a range of sentences, kept on a finished run.

It is stored like any clip of the finder's, so nudging, approving, captions and exports work
on it the same way. Its words and times come from the transcript, and it goes through the
same checks (CLAUDE.md rules 2 and 3). Nothing here approves it: only a person does.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from churchclips.core.models import CandidateRow, Run
from churchclips.core.settings import ClipSettings
from churchclips.finder.schemas import Proposal
from churchclips.finder.validators import Problem, problems
from churchclips.review.service import (
    ReviewError,
    _cut,
    _one_at_a_time,
    editing,
    recheck,
    sermon_map_of,
)
from churchclips.segment import Sentence

TITLE_LIMIT = 60
TRAILING = " ,;:-\u2013\u2014"  # a space, comma, semicolon, colon and dashes


@dataclass(frozen=True)
class Selection:
    """A range of sentences as it would be cut, and what is wrong with it."""

    start: int
    end: int
    start_time: float
    end_time: float
    problems: list[Problem]


def finished_run(session: Session, sermon_id: int, run_id: int | None = None) -> Run:
    """The sermon's newest finished run, or the one asked for. A run that isn't a finished
    run of this sermon is refused."""
    query = select(Run).where(Run.sermon_id == sermon_id, Run.status == "succeeded")
    if run_id is not None:
        query = query.where(Run.id == run_id)
    run = session.scalars(query.order_by(Run.id.desc())).first()
    if run is None:
        raise ReviewError(
            "That run isn't a finished run of this sermon."
            if run_id is not None
            else "This sermon has no finished run."
        )
    return run


def _ordered(start: int, end: int, count: int) -> tuple[int, int]:
    start, end = min(start, end), max(start, end)
    if start < 0 or end >= count:
        raise ReviewError("Those sentences aren't in this sermon.")
    return start, end


def check_selection(
    run: Run, start: int, end: int, sentences: list[Sentence], clips: ClipSettings
) -> Selection:
    """Where a range would be cut and which checks it fails. Changes nothing."""
    start, end = _ordered(start, end, len(sentences))
    first, last = _cut(sentences, start, end, run.sermon.audio_path)
    proposal = Proposal(start=start, end=end, kind="other", idea="", why="", title="")
    found = problems(
        proposal,
        len(sentences),
        sermon_map_of(run),
        last - first,
        clips.min_seconds,
        clips.max_seconds,
    )
    return Selection(start, end, first, last, found)


def _first_words(text: str) -> str:
    """The start of the text as a title: whole words, no more than the title limit. A title
    cut short ends with "…" and still fits, and none ends in a comma or the like."""
    words = text.split()
    if len(" ".join(words)) <= TITLE_LIMIT:
        return " ".join(words).rstrip(TRAILING)
    room = TITLE_LIMIT - 1  # for the "…"
    title = ""
    for word in words:
        joined = f"{title} {word}" if title else word
        if len(joined) > room:
            break
        title = joined
    return (title or text[:room]).rstrip(TRAILING) + "…"


def make_clip(
    session: Session,
    run: Run,
    start: int,
    end: int,
    title: str,
    sentences: list[Sentence],
    clips: ClipSettings,
) -> tuple[CandidateRow, bool]:
    """The clip for these sentences, and whether it is new. The same range, made by a person
    and not edited since, gives the clip that is already there. Done under the same lock as
    every other change to a clip, and saved before it is let go. The session must have no
    unsaved changes when it starts."""
    start, end = _ordered(start, end, len(sentences))
    with _one_at_a_time:
        try:
            same = session.scalars(
                select(CandidateRow)
                .where(
                    CandidateRow.run_id == run.id,
                    CandidateRow.made_by == "person",
                    CandidateRow.start_index == start,
                    CandidateRow.end_index == end,
                    CandidateRow.edited_start_index.is_(None),
                    CandidateRow.edited_end_index.is_(None),
                )
                .order_by(CandidateRow.id)
                .execution_options(populate_existing=True)
            ).first()
            if same is not None:
                return same, False
            c = CandidateRow(
                run_id=run.id,
                start_index=start,
                end_index=end,
                text="",
                kind="other",
                idea="",
                why="Chosen by you",
                title="",
                flags=[],
                made_by="person",
            )
            c.title = " ".join(title.split()) or _first_words(
                " ".join(s.text for s in sentences[start : end + 1])
            )
            c.idea = c.title
            run.candidates.append(c)
            recheck(c, sentences, sermon_map_of(run), clips, run.sermon.audio_path)
            session.commit()
            return c, True
        except BaseException:
            session.rollback()
            raise


def remove_clip(session: Session, candidate_id: int) -> None:
    """Take out a clip a person made, whatever its status. A finder's clip is kept."""
    with editing(session, candidate_id) as c:
        if c.made_by != "person":
            raise ReviewError("Only a clip you made can be removed.")
        from churchclips.youtube.service import BUSY, active

        if active(session, candidate_id=candidate_id):
            raise ReviewError(BUSY)
        session.delete(c)
