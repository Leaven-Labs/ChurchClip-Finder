"""One list of clips for a sermon, put together from all its finished runs.

A church can run the finder on one sermon several times. Each run keeps its own clips and
decisions; this module reads them together so that nothing seems lost. It only reads: no row
is changed. A moment of the sermon that more than one run found is shown once.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from churchclips.core.models import CandidateRow, Run, Sermon
from churchclips.core.models import Sentence as SentenceRow
from churchclips.finder.ranking import DUPLICATE_OVERLAP, Rankable, overlap_share
from churchclips.review.service import runs_for

_NEVER = float("inf")


@dataclass
class Moment:
    lead: CandidateRow
    others: list[CandidateRow]
    found_in: int
    """Runs that showed it: those with a clip that has a rank."""
    found_again: bool
    """The lead was rejected and a later run showed the same moment."""


@dataclass
class Board:
    sermon: Sermon
    runs: list[Run]
    """Every run, newest first."""
    run: Run | None
    """The chosen run, else the newest finished one."""
    only: bool
    """The board is limited to that run."""
    moments: list[Moment] = field(default_factory=list)
    worth_a_look: list[CandidateRow] = field(default_factory=list)
    needs_a_fix: list[CandidateRow] = field(default_factory=list)
    unusable: list[CandidateRow] = field(default_factory=list)


Span = tuple[float, float]
Sentences = dict[tuple[int, int], Span]
RangeKey = tuple[int, int, int]
"""Transcript, first sentence and last sentence of a clip as it was proposed."""


def _range_key(run: Run, c: CandidateRow) -> RangeKey:
    return (run.transcript_id, c.start_index, c.end_index)


def _sentences(session: Session, transcript_ids: set[int]) -> Sentences:
    """Start and end of every sentence, by (transcript, sentence number). The transcripts'
    word lists are large, so only the sentence rows are read."""
    rows = session.execute(
        select(
            SentenceRow.transcript_id, SentenceRow.index, SentenceRow.start, SentenceRow.end
        ).where(SentenceRow.transcript_id.in_(transcript_ids))
    )
    return {(t, i): (start, end) for t, i, start, end in rows}


def _span_of(run: Run, c: CandidateRow, sentences: Sentences) -> Span | None:
    """Where the clip was proposed, from its own run's transcript. A later nudge doesn't
    change it, so a card stays where it was found."""
    if c.start_time is None or c.end_time is None:
        return None
    first = sentences.get((run.transcript_id, c.start_index))
    last = sentences.get((run.transcript_id, c.end_index))
    if first is None or last is None or last[1] <= first[0]:
        return None
    return first[0], last[1]


def _overlap(a: Span, b: Span) -> float:
    return overlap_share(Rankable(0, a[0], a[1], 0.0, ""), Rankable(0, b[0], b[1], 0.0, ""))


def _sermon_order(c: CandidateRow) -> tuple[bool, float, int, int]:
    return (c.start_time is None, c.start_time or 0.0, c.start_index, c.id)


def build_board(session: Session, sermon_id: int, run_id: int | None = None) -> Board:
    sermon = session.get(Sermon, sermon_id)
    if sermon is None:
        raise LookupError(sermon_id)
    runs = runs_for(session, sermon_id)
    finished = [r for r in runs if r.status == "succeeded"]
    chosen = next((r for r in finished if r.id == run_id), None) if run_id else None
    board = Board(sermon, runs, chosen or (finished[0] if finished else None), chosen is not None)
    scope = [chosen] if chosen else finished
    if not scope:
        return board

    by_id = {r.id: r for r in scope}
    base = scope[0].transcript_id
    clips = list(session.scalars(select(CandidateRow).where(CandidateRow.run_id.in_(list(by_id)))))
    sentences = _sentences(session, {r.transcript_id for r in scope})

    pool: list[tuple[CandidateRow, Span]] = []
    left: list[CandidateRow] = []
    for c in clips:
        run = by_id[c.run_id]
        on_base = run.transcript_id == base
        decided = c.status != "proposed"
        span = _span_of(run, c, sentences)
        if span is not None and (decided or (on_base and c.rank is not None)):
            pool.append((c, span))
        elif on_base:
            left.append(c)  # not shown or decided, or with no usable times

    board.moments = _group(pool, scope[0].id)
    _second_chance(board, left, by_id, sentences)
    return board


def _group(pool: list[tuple[CandidateRow, Span]], newest: int) -> list[Moment]:
    """Decisions first, then newest run first, then best rank. A clip joins the first moment
    whose lead is from another run and overlaps it; only the lead is compared, so overlaps
    are never chained."""
    standing = {"approved": 0, "rejected": 1}
    ordered = sorted(
        pool,
        key=lambda p: (standing.get(p[0].status, 2), -p[0].run_id, p[0].rank or _NEVER, p[0].id),
    )
    groups: list[tuple[Span, list[CandidateRow]]] = []
    for c, span in ordered:
        home = None
        if c.status != "approved":
            home = next(
                (
                    members
                    for lead_span, members in groups
                    if members[0].run_id != c.run_id
                    and _overlap(span, lead_span) > DUPLICATE_OVERLAP
                ),
                None,
            )
        if home is None:
            groups.append((span, [c]))
        else:
            home.append(c)

    moments = []
    for _, members in groups:
        lead = members[0]
        shown = {m.run_id for m in members if m.rank is not None}
        again = lead.status == "rejected" and any(
            m.run_id > lead.run_id and m.rank is not None for m in members[1:]
        )
        moments.append(Moment(lead, members[1:], len(shown), again))

    def position(m: Moment) -> tuple[int, float, int, float]:
        members = [m.lead, *m.others]
        in_newest = [x.rank for x in members if x.run_id == newest and x.rank is not None]
        if in_newest:
            return (0, float(min(in_newest)), 0, 0.0)
        best = min((x.rank for x in members if x.rank is not None), default=_NEVER)
        return (1, float(best), -m.lead.run_id, m.lead.start_time or 0.0)

    return sorted(moments, key=position)


def _second_chance(
    board: Board, candidates: list[CandidateRow], runs: dict[int, Run], sentences: Sentences
) -> None:
    """Clips nobody showed or decided, or with no usable times, on the newest transcript. A
    range that is already in a moment, or in a newer run's list, is left out."""
    seen = {_range_key(runs[c.run_id], c) for m in board.moments for c in (m.lead, *m.others)}
    for c in sorted(candidates, key=lambda c: -c.run_id):
        run = runs[c.run_id]
        key = _range_key(run, c)
        if key in seen:
            continue
        seen.add(key)
        if _span_of(run, c, sentences) is None:
            board.unusable.append(c)
        elif c.failed_check:
            board.needs_a_fix.append(c)
        else:
            board.worth_a_look.append(c)
    for group in (board.worth_a_look, board.needs_a_fix, board.unusable):
        group.sort(key=_sermon_order)


def approved_clips(board: Board) -> list[CandidateRow]:
    """Every approved clip, in sermon order. Times decide, so that clips from an older
    transcript fall in the right place."""
    approved = [c for m in board.moments for c in (m.lead, *m.others) if c.status == "approved"]
    return sorted(approved, key=lambda c: (c.start_time or 0.0, c.id))
