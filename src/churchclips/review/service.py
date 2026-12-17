"""What a person does on the review page, applied to the stored run.

Times and text always come from the transcript (CLAUDE.md rule 2), and a nudged clip goes
through the same checks as a proposed one (rule 3). Only a person approves (rule 4).
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from churchclips.core.models import CandidateRow, Run, Sermon
from churchclips.core.settings import ClipSettings
from churchclips.finder.cutpoints import cut_points
from churchclips.finder.schemas import Proposal, SermonMap
from churchclips.finder.validators import OVERRIDABLE, Problem, flags, problems, with_answers
from churchclips.segment import Sentence

REJECT_REASONS = {
    "out_of_context": "Out of context",
    "weak_opening": "Weak opening",
    "weak_ending": "Weak ending",
    "too_long": "Too long",
    "not_interesting": "Not interesting",
    "other": "Other",
}


class ReviewError(ValueError):
    """An action that can't be done, with a message for the person."""


@dataclass
class RunView:
    sermon: Sermon
    run: Run | None
    runs: list[Run]
    shown: list[CandidateRow]
    others: list[CandidateRow]


def runs_for(session: Session, sermon_id: int) -> list[Run]:
    return list(
        session.scalars(select(Run).where(Run.sermon_id == sermon_id).order_by(Run.id.desc()))
    )


def load_run(session: Session, sermon_id: int, run_id: int | None = None) -> RunView:
    sermon = session.get(Sermon, sermon_id)
    if sermon is None:
        raise LookupError(sermon_id)
    runs = runs_for(session, sermon_id)
    succeeded = [r for r in runs if r.status == "succeeded"]
    run = next((r for r in runs if r.id == run_id), None) if run_id else None
    run = run or (succeeded[0] if succeeded else None)
    if run is None:
        return RunView(sermon, None, runs, [], [])
    shown = sorted((c for c in run.candidates if c.rank), key=lambda c: c.rank or 0)
    others = sorted(
        (c for c in run.candidates if not c.rank), key=lambda c: (c.start_index, c.end_index)
    )
    return RunView(sermon, run, runs, shown, others)


def current_range(c: CandidateRow) -> tuple[int, int]:
    start = c.edited_start_index if c.edited_start_index is not None else c.start_index
    end = c.edited_end_index if c.edited_end_index is not None else c.end_index
    return start, end


def sermon_map_of(run: Run) -> SermonMap:
    m = run.sermon_map
    if m is None:
        raise ReviewError("This run has no sermon map.")
    return SermonMap.model_validate(
        {
            "big_idea": m.big_idea,
            "points": m.points,
            "stories": m.stories,
            "setups": m.setups,
            "excluded": m.excluded,
        }
    )


@lru_cache(maxsize=2)
def _audio(path: str) -> np.ndarray | None:
    from churchclips.ingest import load_wav

    try:
        return load_wav(Path(path))
    except (OSError, ValueError):
        return None


def _proposal(c: CandidateRow) -> Proposal:
    start, end = current_range(c)
    return Proposal(start=start, end=end, kind=c.kind, idea=c.idea, why=c.why, title=c.title)


def _length(c: CandidateRow, count: int) -> float | None:
    start, end = current_range(c)
    if 0 <= start <= end < count and c.start_time is not None and c.end_time is not None:
        return c.end_time - c.start_time
    return None


def problems_now(
    c: CandidateRow,
    sentences: list[Sentence],
    clips: ClipSettings,
    sermon_map: SermonMap | None = None,
) -> list[Problem]:
    """Every problem with the clip as it stands, worked out again from its current range
    and its own run's sermon map. Never read from ``failed_check``, so a stored value
    can't let a clip through. A clip that passed its length check when the run was made
    keeps that pass, even if the length settings have changed since."""
    found = problems(
        _proposal(c),
        len(sentences),
        sermon_map or sermon_map_of(c.run),
        _length(c, len(sentences)),
        clips.min_seconds,
        clips.max_seconds,
    )
    if c.failed_check is None:
        found = [p for p in found if p.code not in ("too_short", "too_long")]
    return found


def recheck(
    c: CandidateRow,
    sentences: list[Sentence],
    sermon_map: SermonMap,
    clips: ClipSettings,
    audio_path: str | None,
) -> None:
    """Recompute cut points, text, flags and checks for the candidate's current range."""
    start, end = current_range(c)
    proposal = _proposal(c)
    if 0 <= start <= end < len(sentences):
        audio = _audio(audio_path) if audio_path else None
        c.start_time, c.end_time = cut_points(sentences, start, end, audio)
        c.text = " ".join(s.text for s in sentences[start : end + 1])
        c.flags = flags(proposal, sentences)
    found = problems(
        proposal,
        len(sentences),
        sermon_map,
        _length(c, len(sentences)),
        clips.min_seconds,
        clips.max_seconds,
    )
    c.failed_check = found[0].message if found else None


def _edited(c: CandidateRow, start: int, end: int) -> None:
    """Set the person's range (none if it's the original), and un-approve the clip."""
    c.edited_start_index, c.edited_end_index = start, end
    if (start, end) == (c.start_index, c.end_index):
        c.edited_start_index = c.edited_end_index = None
    c.override = None
    if c.status == "approved":
        c.status = "proposed"  # an approved clip that changes must be approved again
        c.decision_reason = None


def nudge(
    session: Session,
    candidate_id: int,
    edge: str,
    delta: int,
    sentences: list[Sentence],
    clips: ClipSettings,
) -> CandidateRow:
    c = _candidate(session, candidate_id)
    if edge not in ("start", "end") or delta not in (-1, 1):
        raise ReviewError("Nudge the start or the end by one sentence.")
    start, end = current_range(c)
    if edge == "start":
        start += delta
    else:
        end += delta
    if start < 0 or end >= len(sentences):
        raise ReviewError("That would go past the start or end of the sermon.")
    if start > end:
        raise ReviewError("A clip needs at least one sentence.")
    _edited(c, start, end)
    recheck(c, sentences, sermon_map_of(c.run), clips, c.run.sermon.audio_path)
    session.commit()
    return c


def include_answer(
    session: Session, candidate_id: int, sentences: list[Sentence], clips: ClipSettings
) -> CandidateRow:
    """Widen the clip to take in the whole answer to every setup it raises."""
    c = _candidate(session, candidate_id)
    start, end = current_range(c)
    if not 0 <= start <= end < len(sentences):
        raise ReviewError("This clip's sentence range is not in the transcript.")
    sermon_map = sermon_map_of(c.run)
    _edited(c, *with_answers(start, end, sermon_map))
    recheck(c, sentences, sermon_map, clips, c.run.sermon.audio_path)
    session.commit()
    return c


def decide(
    session: Session,
    candidate_id: int,
    action: str,
    reason: str = "",
    note: str = "",
    *,
    sentences: list[Sentence],
    clips: ClipSettings,
) -> CandidateRow:
    c = _candidate(session, candidate_id)
    if action in ("approve", "approve_anyway"):
        found = problems_now(c, sentences, clips)
        blocking = found if action == "approve" else [p for p in found if p.code not in OVERRIDABLE]
        if blocking:
            what = "; ".join(p.message for p in blocking)
            raise ReviewError(f"Can't approve: {what}. Nudge it into shape first.")
        c.status, c.decision_reason = "approved", None
        c.override = (
            [{"code": p.code, "message": p.message} for p in found]
            if action == "approve_anyway" and found
            else None
        )
    elif action == "reject":
        if reason not in REJECT_REASONS:
            raise ReviewError("Choose why it's rejected.")
        note = note.strip()
        if reason == "other" and not note:
            raise ReviewError("Say why, in a few words.")
        c.status = "rejected"
        c.decision_reason = REJECT_REASONS[reason] + (f": {note}" if note else "")
        c.override = None
    elif action == "undo":
        c.status, c.decision_reason, c.override = "proposed", None, None
    else:
        raise ReviewError(f"Unknown action {action!r}.")
    session.commit()
    return c


def approved(run: Run) -> list[CandidateRow]:
    """Approved clips in the order they occur in the sermon."""
    return sorted(
        (c for c in run.candidates if c.status == "approved"),
        key=lambda c: (c.start_time or 0.0, c.id),
    )


def _candidate(session: Session, candidate_id: int) -> CandidateRow:
    c = session.get(CandidateRow, candidate_id)
    if c is None:
        raise LookupError(candidate_id)
    return c
