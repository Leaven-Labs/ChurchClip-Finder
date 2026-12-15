"""Building a vertical clip from a reviewed candidate."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy.orm import Session

from churchclips.core.models import CandidateRow, Transcript
from churchclips.review.service import current_range
from churchclips.vertical.captions import CaptionWord, apply_corrections, clip_words
from churchclips.vertical.render import VerticalClip, VerticalError


def caption_words(session: Session, c: CandidateRow, corrected: bool = True) -> list[CaptionWord]:
    """The transcript's words for the candidate's current sentences, timed from its
    cut start, with a person's corrections applied when asked."""
    transcript = session.get(Transcript, c.run.transcript_id)
    if transcript is None or c.start_time is None:
        raise VerticalError("This clip has no transcript to caption.")
    first, last = current_range(c)
    by_index = {s.index: s for s in transcript.sentences}
    if first not in by_index or last not in by_index:
        raise VerticalError("This clip's sentences are not in the transcript.")
    words = clip_words(
        transcript.words, by_index[first].first_word, by_index[last].last_word, c.start_time
    )
    return apply_corrections(words, c.caption_words) if corrected else words


def default_crop(c: CandidateRow) -> float:
    if c.crop_x is not None:
        return c.crop_x
    last = c.run.sermon.last_crop_x
    return last if last is not None else 0.5


def vertical_clip(session: Session, c: CandidateRow) -> VerticalClip:
    if c.start_time is None or c.end_time is None:
        raise VerticalError("This clip has no times.")
    source = Path(c.run.sermon.source_path)
    if not source.is_file():
        raise VerticalError(f"The original video is no longer at {source}.")
    return VerticalClip(
        source=source,
        start=c.start_time,
        end=c.end_time,
        crop_center=default_crop(c),
        words=caption_words(session, c),
        title=c.title_override if c.title_override is not None else c.title,
    )
