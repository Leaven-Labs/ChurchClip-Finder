"""Building a vertical clip from a reviewed candidate."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy.orm import Session

from churchclips.core.models import CandidateRow, Transcript
from churchclips.review.service import current_range
from churchclips.vertical.captions import CaptionWord, apply_corrections, clip_words
from churchclips.vertical.framing import window_fraction
from churchclips.vertical.render import VerticalClip, VerticalError, probe_size
from churchclips.vertical.tracking import Track, TrackingError, track

MIN_FOUND = 0.3
"""Below this share of samples with the preacher's face, hold the window still."""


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
