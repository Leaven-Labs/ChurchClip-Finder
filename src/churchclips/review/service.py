"""What a person does on the review page, applied to the stored run.

Times and text always come from the transcript (CLAUDE.md rule 2), and a nudged clip goes
through the same checks as a proposed one (rule 3). Only a person approves (rule 4).
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from churchclips.core.models import CandidateRow, Run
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


_one_at_a_time = threading.Lock()


class ClipGone(LookupError):
    """The clip was removed since it was loaded. The pages answer it with a 404."""


@contextmanager
def editing(session: Session, candidate_id: int) -> Iterator[CandidateRow]:
    """The clip as the database has it now, with every other change to a clip held back until
    this one is saved. Without this, an approval and a nudge that overlap could each check the
    clip before the other saved, and leave it approved without its whole answer.

    Commits at the end, or undoes everything if there was an error. The session must have no
    unsaved changes when it starts, because the clip is read again."""
    with _one_at_a_time:
        try:
            c = session.get(CandidateRow, candidate_id, populate_existing=True)
            if c is None:
                raise ClipGone(candidate_id)
            yield c
            session.commit()
        except BaseException:
            session.rollback()
            raise


class ReviewError(ValueError):
    """An action that can't be done, with a message for the person. A refusal to approve also
    carries the problems behind it, so the pages can say them in plain words."""

    def __init__(self, message: str, problems: list[Problem] | None = None) -> None:
        super().__init__(message)
        self.problems = problems or []


OUTDATED = "This clip changed in another tab. Here it is now."


def _same_as_shown(c: CandidateRow, shown: tuple[int, int] | None) -> None:
    """Refuse a decision made on a card that no longer shows the clip's sentences: it would
    act on a clip the person didn't see. Without ``shown`` (the range the card showed), the
    decision is taken on the clip as it is."""
    if shown is not None and tuple(shown) != current_range(c):
        raise ReviewError(OUTDATED)


def advice(found: list[Problem]) -> str:
    """What to do next about the problems that stopped an approval; nothing for a bad range."""
    codes = {p.code for p in found}
    if "unanswered_setup" in codes:
        return "Include the answer first."
    if "range" in codes:
        return ""
    return "Nudge it into shape, or approve it anyway."


def runs_for(session: Session, sermon_id: int) -> list[Run]:
    return list(
        session.scalars(select(Run).where(Run.sermon_id == sermon_id).order_by(Run.id.desc()))
    )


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
    and its own run's sermon map. A stored ``failed_check`` never adds a problem, so it
    can't let a clip through or hold one back. It is read for one thing only: a clip with
    none, which passed every check when the run was made, keeps its length pass even if the
    length settings have changed since."""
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


def _cut(
    sentences: list[Sentence], start: int, end: int, audio_path: str | None
) -> tuple[float, float]:
    audio = _audio(audio_path) if audio_path else None
    return cut_points(sentences, start, end, audio)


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
    if c.made_by == "person":  # a title a person wrote, or cut to fit, is never too long
        proposal = proposal.model_copy(update={"title": ""})
    if 0 <= start <= end < len(sentences):
        c.start_time, c.end_time = _cut(sentences, start, end, audio_path)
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
    with editing(session, candidate_id) as c:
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
    return c


def _range_with_answers(
    c: CandidateRow, sentences: list[Sentence], sermon_map: SermonMap
) -> tuple[int, int]:
    """The range the clip would have with the whole answer to every setup it raises. The one
    place that works it out, for both the button's label and the action."""
    start, end = current_range(c)
    if not 0 <= start <= end < len(sentences):
        raise ReviewError("This clip's sentence range is not in the transcript.")
    return with_answers(start, end, sermon_map)


def length_with_answers(
    c: CandidateRow, sentences: list[Sentence], sermon_map: SermonMap
) -> float | None:
    """How long the clip would be after Include the answer, from the cut points that range
    would get. Changes nothing. None when the range is not in the transcript."""
    try:
        start, end = _range_with_answers(c, sentences, sermon_map)
    except ReviewError:
        return None
    first, last = _cut(sentences, start, end, c.run.sermon.audio_path)
    return last - first


def include_answer(
    session: Session,
    candidate_id: int,
    sentences: list[Sentence],
    clips: ClipSettings,
    shown: tuple[int, int] | None = None,
) -> CandidateRow:
    """Widen the clip to take in the whole answer to every setup it raises."""
    with editing(session, candidate_id) as c:
        _same_as_shown(c, shown)
        sermon_map = sermon_map_of(c.run)
        _edited(c, *_range_with_answers(c, sentences, sermon_map))
        recheck(c, sentences, sermon_map, clips, c.run.sermon.audio_path)
    return c


def reset(
    session: Session,
    candidate_id: int,
    sentences: list[Sentence],
    clips: ClipSettings,
    shown: tuple[int, int] | None = None,
) -> CandidateRow:
    """Back to the clip as it was found: the edited range goes, the checks run again, and an
    approved clip is proposed again. A clip nobody edited is left exactly as it is."""
    with editing(session, candidate_id) as c:
        _same_as_shown(c, shown)
        if c.edited_start_index is None and c.edited_end_index is None:
            return c
        _edited(c, c.start_index, c.end_index)
        recheck(c, sentences, sermon_map_of(c.run), clips, c.run.sermon.audio_path)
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
    shown: tuple[int, int] | None = None,
) -> CandidateRow:
    with editing(session, candidate_id) as c:
        if action != "undo":
            _same_as_shown(c, shown)
        if action in ("approve", "approve_anyway"):
            found = problems_now(c, sentences, clips)
            blocking = (
                found if action == "approve" else [p for p in found if p.code not in OVERRIDABLE]
            )
            if blocking:
                what = "; ".join(p.message for p in blocking)
                raise ReviewError(f"Can't approve: {what}. {advice(blocking)}".rstrip(), blocking)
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
    return c
