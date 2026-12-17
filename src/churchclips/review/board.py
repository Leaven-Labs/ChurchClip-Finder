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
    """Runs that showed it: those with a clip that has a rank. 0 for a clip a person made."""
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
    change it, so a card stays where it was found. When the proposed range was impossible,
    the clip's own times stand in; with no times at all there is no span."""
    first = sentences.get((run.transcript_id, c.start_index))
    last = sentences.get((run.transcript_id, c.end_index))
    if first is not None and last is not None and last[1] > first[0]:
        return first[0], last[1]
    if c.start_time is not None and c.end_time is not None and c.end_time > c.start_time:
        return c.start_time, c.end_time
    return None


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
    clips = list(session.scalars(select(CandidateRow).where(CandidateRow.run_id.in_(list(by_id)))))
    if chosen:  # a clip a person made belongs to the whole sermon, not to one run's view
        clips = [c for c in clips if c.made_by != "person"]
    sentences = _sentences(session, {r.transcript_id for r in scope})

    pool: list[tuple[CandidateRow, Span]] = []
    left: list[tuple[CandidateRow, Span | None]] = []
    for c in clips:
        span = _span_of(by_id[c.run_id], c, sentences)
        if c.made_by == "person":
            if span is not None:  # always shown, decided or not, and never in a second chance
                pool.append((c, span))
        elif span is not None and (c.rank is not None or c.status != "proposed"):
            pool.append((c, span))
        elif span is None or c.status == "proposed":
            left.append((c, span))  # not shown or decided, or with no times at all

    board.moments = _group(pool, scope[0].id)
    seen: set[object] = {span for c, span in pool if c.made_by != "person"}
    _second_chance(board, left, by_id, seen)
    return board


def _same(a: tuple[CandidateRow, Span], b: tuple[CandidateRow, Span]) -> bool:
    """The same moment of the sermon in another run. A clip a person made is never the same
    as another: it stands on its own."""
    if "person" in (a[0].made_by, b[0].made_by):
        return False
    return a[0].run_id != b[0].run_id and _overlap(a[1], b[1]) > DUPLICATE_OVERLAP


def _group(pool: list[tuple[CandidateRow, Span]], newest: int) -> list[Moment]:
    """Every decided clip, and every clip a person made, leads its own moment. An undecided
    clip joins the first moment whose lead is the same moment of the sermon (another run,
    overlapping by more than half the shorter); only the lead is compared, so overlaps are
    never chained.

    A clip a person made comes first among the undecided, in sermon order by its current
    start; once decided it comes after the finder's moments, in the same order."""
    standing = {"approved": 0, "rejected": 1}
    ordered = sorted(
        pool,
        key=lambda p: (standing.get(p[0].status, 2), -p[0].run_id, p[0].rank or _NEVER, p[0].id),
    )
    groups: list[tuple[tuple[CandidateRow, Span], list[CandidateRow]]] = []
    for item in ordered:
        home = None
        if item[0].status == "proposed":
            home = next((members for lead, members in groups if _same(item, lead)), None)
        if home is None:
            groups.append((item, [item[0]]))
        else:
            home.append(item[0])

    moments = []
    for lead, members in groups:
        # Counted over the whole pool, so approving a clip never changes it.
        twins = [c for c, span in pool if _same((c, span), lead) and c.rank is not None]
        shown = {c.run_id for c in twins} | (
            {lead[0].run_id} if lead[0].rank is not None else set()
        )
        again = lead[0].status == "rejected" and any(c.run_id > lead[0].run_id for c in twins)
        moments.append(Moment(lead[0], members[1:], len(shown), again))

    def position(m: Moment) -> tuple[int, int, float, int, float]:
        if m.lead.made_by == "person":
            decided = m.lead.status != "proposed"
            return (2 if decided else 0, 0, m.lead.start_time or 0.0, m.lead.id, 0.0)
        members = [m.lead, *m.others]
        in_newest = [x.rank for x in members if x.run_id == newest and x.rank is not None]
        if in_newest:
            return (1, 0, float(min(in_newest)), 0, 0.0)
        best = min((x.rank for x in members if x.rank is not None), default=_NEVER)
        return (1, 1, float(best), -m.lead.run_id, m.lead.start_time or 0.0)

    return sorted(moments, key=position)


def _second_chance(
    board: Board,
    candidates: list[tuple[CandidateRow, Span | None]],
    runs: dict[int, Run],
    seen: set[object],
) -> None:
    """Clips nobody showed or decided, or with no times at all. A span that is already in a
    moment, or was listed from the same or a newer run, is left out, unless the clip was
    nudged: a person's edit is always listed."""
    for c, span in sorted(candidates, key=lambda p: -p[0].run_id):
        run = runs[c.run_id]
        key = span if span is not None else (run.transcript_id, c.start_index, c.end_index)
        edited = c.edited_start_index is not None or c.edited_end_index is not None
        if not edited:  # a person's edit is always listed, and doesn't hide anyone else's clip
            if key in seen:
                continue
            seen.add(key)
        if span is None:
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
