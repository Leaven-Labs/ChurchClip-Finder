"""Building a vertical clip from a reviewed candidate."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy.orm import Session

from churchclips.core.models import CandidateRow, Transcript
from churchclips.core.settings import Settings
from churchclips.review.service import current_range
from churchclips.vertical.captions import (
    CaptionWord,
    apply_corrections,
    clip_words,
    parse_correction,
)
from churchclips.vertical.framing import Framing, window_fraction
from churchclips.vertical.looks import Look, look_for_words, look_of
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


def framing_of(c: CandidateRow) -> Framing:
    """The clip's framing; else the one last chosen for its sermon; else the default.
    Clips and sermons framed before framing had a shape and zoom kept only how far across the
    window was (``crop_x``), which still counts."""
    if c.framing:
        return Framing.from_json(c.framing)
    if c.crop_x is not None:
        return Framing(x=min(1.0, max(0.0, c.crop_x)))
    sermon = c.run.sermon
    if sermon.last_framing:
        return Framing.from_json(sermon.last_framing)
    if sermon.last_crop_x is not None:
        return Framing(x=min(1.0, max(0.0, sermon.last_crop_x)))
    return Framing()


def track_key(c: CandidateRow, window: float) -> list[float]:
    """What a computed path was worked out for: the clip's times, where the window started,
    and how wide it was."""
    assert c.start_time is not None and c.end_time is not None
    return [
        round(c.start_time, 3),
        round(c.end_time, 3),
        round(framing_of(c).x, 3),
        round(window, 4),
    ]


def follows(c: CandidateRow, default: bool) -> bool:
    return c.follow_preacher if c.follow_preacher is not None else default


def track_for(c: CandidateRow, ffmpeg: Path, ffprobe: Path) -> Track | None:
    """The clip's tracked path: reused when it was computed for the same times and
    starting position, computed (a few seconds) otherwise. None when the preacher's
    face is found too rarely to follow."""
    if c.start_time is None or c.end_time is None:
        return None
    source = Path(c.run.sermon.source_path)
    try:
        window = window_fraction(*probe_size(ffprobe, source), framing_of(c))
    except (VerticalError, OSError):
        return None
    if window >= 1.0:  # the window is as wide as the video: there is nowhere to move it
        return None
    key = track_key(c, window)
    if c.track and c.track.get("key") == key:
        tr = Track.from_json(c.track)
    else:
        start = framing_of(c).x
        try:
            tr = track(ffmpeg, source, c.start_time, c.end_time, start, window)
        except (TrackingError, VerticalError, OSError):
            return None  # the clip is still made, with the window held still
        c.track = {**tr.to_json(), "key": key}
    return tr if tr.found >= MIN_FOUND else None


FONT_MISSING = (
    "The chosen font can't show every letter in this clip's words, so it uses Instrument Sans."
)


def clip_look(
    session: Session, c: CandidateRow, settings: Settings, words: list[CaptionWord]
) -> tuple[Look, list[str]]:
    """The look the clip is drawn in, and notes for the page: a look it relied on was
    removed, or its font can't show every letter of its words, title and end card."""
    look, note = look_of(c, settings, session)
    notes = [note] if note else []
    title = c.title_override if c.title_override is not None else c.title
    texts = [w.text for w in words] + [title, settings.vertical.end_card_line1]
    look, missing = look_for_words(look, texts)
    if missing:
        notes.append(FONT_MISSING)
    return look, notes


def vertical_clip(
    session: Session,
    c: CandidateRow,
    settings: Settings,
    ffmpeg: Path | None = None,
    ffprobe: Path | None = None,
) -> VerticalClip:
    if c.start_time is None or c.end_time is None:
        raise VerticalError("This clip has no times.")
    source = Path(c.run.sermon.source_path)
    if not source.is_file():
        raise VerticalError(f"The original video is no longer at {source}.")
    words = caption_words(session, c)
    follow_default = settings.vertical.follow_preacher
    return VerticalClip(
        source=source,
        start=c.start_time,
        end=c.end_time,
        framing=framing_of(c),
        words=words,
        title=c.title_override if c.title_override is not None else c.title,
        track=(
            track_for(c, ffmpeg, ffprobe)
            if ffmpeg and ffprobe and follows(c, follow_default)
            else None
        ),
        follow=follows(c, follow_default),
        look=clip_look(session, c, settings, words)[0],
    )
