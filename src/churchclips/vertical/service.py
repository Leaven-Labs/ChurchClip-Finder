"""Building a vertical clip from a reviewed candidate."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy.orm import Session

from churchclips.core.models import CandidateRow, Transcript
from churchclips.review.service import current_range
from churchclips.vertical.captions import (
    CaptionWord,
    apply_corrections,
    clip_words,
    parse_correction,
)
from churchclips.vertical.framing import window_fraction
from churchclips.vertical.render import VerticalClip, VerticalError, probe_size
from churchclips.vertical.tracking import Track, TrackingError, track

MIN_FOUND = 0.3
"""Below this share of samples with the preacher's face, hold the window still."""


def caption_words(session: Session, c: CandidateRow, corrected: bool = True) -> list[CaptionWord]:
    """The transcript's words for the candidate's current sentences, timed from its
    cut start. A person's corrections are applied when asked, but only to the sentences they
    were made for."""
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
    return apply_corrections(words, c.caption_words) if corrected and fixes_fit(c, words) else words


def fixes_fit(c: CandidateRow, words: list[CaptionWord]) -> bool:
    """Whether the clip has caption corrections, made for the sentences it has now.
    ``words`` are its caption words; corrections from an older version may not match them."""
    return (
        bool(c.caption_words)
        and c.caption_range == list(current_range(c))
        and len(c.caption_words or []) == len(words)
    )


def save_captions(session: Session, c: CandidateRow, text: str) -> None:
    """Keep the corrections in the caption box for the clip's current sentences. The
    transcript's own words mean no corrections, but leave any made for other sentences alone:
    the box shows the transcript's words then, and is sent along with the title."""
    original = caption_words(session, c, corrected=False)
    words = parse_correction(text)
    if not words or words == [w.text for w in original]:
        if fixes_fit(c, original):
            c.caption_words = c.caption_range = None
        return
    apply_corrections(original, words)  # raises CaptionError unless they match one for one
    c.caption_words, c.caption_range = words, list(current_range(c))


def default_crop(c: CandidateRow) -> float:
    if c.crop_x is not None:
        return c.crop_x
    last = c.run.sermon.last_crop_x
    return last if last is not None else 0.5


def follows(c: CandidateRow, default: bool) -> bool:
    return c.follow_preacher if c.follow_preacher is not None else default


def track_for(c: CandidateRow, ffmpeg: Path, ffprobe: Path) -> Track | None:
    """The clip's tracked path: reused when it was computed for the same times and
    starting position, computed (a few seconds) otherwise. None when the preacher's
    face is found too rarely to follow."""
    if c.start_time is None or c.end_time is None:
        return None
    key = [round(c.start_time, 3), round(c.end_time, 3), round(default_crop(c), 3)]
    if c.track and c.track.get("key") == key:
        tr = Track.from_json(c.track)
    else:
        source = Path(c.run.sermon.source_path)
        try:
            window = window_fraction(*probe_size(ffprobe, source))
            tr = track(ffmpeg, source, c.start_time, c.end_time, default_crop(c), window)
        except (TrackingError, VerticalError, OSError):
            return None  # the clip is still made, with the window held still
        c.track = {**tr.to_json(), "key": key}
    return tr if tr.found >= MIN_FOUND else None


def vertical_clip(
    session: Session,
    c: CandidateRow,
    follow_default: bool = False,
    ffmpeg: Path | None = None,
    ffprobe: Path | None = None,
) -> VerticalClip:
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
        track=(
            track_for(c, ffmpeg, ffprobe)
            if ffmpeg and ffprobe and follows(c, follow_default)
            else None
        ),
    )
