"""Captions from the transcript's own words and timings (CLAUDE.md rule 1).

A person may correct a misheard word, one for one: the number of words and every
timing stay the same, and nothing is generated or reworded.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from churchclips.vertical.looks import Look

MAX_WORDS = 4
MAX_CHARS = 22
PAUSE = 0.3
LINGER = 0.4
CLOSERS = "\"')]\u201d\u2019"


class CaptionError(ValueError):
    pass


@dataclass(frozen=True)
class CaptionWord:
    text: str
    start: float
    end: float
    """Seconds from the start of the clip."""


@dataclass(frozen=True)
class CaptionState:
    """One picture of captions: the chunk's words, which one is being spoken, when."""

    words: tuple[str, ...]
    active: int
    start: float
    end: float


def clip_words(
    words: Sequence[dict], first: int, last: int, clip_start: float
) -> list[CaptionWord]:
    """The transcript words first..last (inclusive), timed from the clip's start."""
    return [
        CaptionWord(w["text"].strip(), w["start"] - clip_start, w["end"] - clip_start)
        for w in words[first : last + 1]
        if w["text"].strip()
    ]


def apply_corrections(
    words: list[CaptionWord], corrected: Sequence[str] | None
) -> list[CaptionWord]:
    """Replace word texts one for one with a person's corrections."""
    if not corrected:
        return words
    if len(corrected) != len(words):
        raise CaptionError(
            f"The corrected caption has {len(corrected)} words; the transcript has "
            f"{len(words)}. Correct words one for one (fix spelling, don't add or remove)."
        )
    if any(not w.strip() or len(w.split()) != 1 for w in corrected):
        raise CaptionError("Each corrected word must be a single word.")
    return [CaptionWord(t.strip(), w.start, w.end) for t, w in zip(corrected, words, strict=True)]


def parse_correction(text: str) -> list[str]:
    return text.split()


def chunks(words: Sequence[CaptionWord], look: Look | None = None) -> list[list[CaptionWord]]:
    """Group words into short captions: at most 4 words (or the look's number) and about 22
    characters (fewer for bigger text), breaking at sentence ends, commas and pauses. A look
    other than Classic also never takes more than two lines at its font and size."""
    from churchclips.vertical.looks import CLASSIC

    max_words = look.words if look else MAX_WORDS
    max_chars = MAX_CHARS * 100 / look.size if look else MAX_CHARS
    measure = look is not None and look != CLASSIC

    def too_big(group: list[CaptionWord]) -> bool:
        if len(" ".join(x.text for x in group)) > max_chars:
            return True
        if not measure:
            return False
        from churchclips.vertical.draw import caption_lines

        assert look is not None
        return caption_lines(tuple(x.text for x in group), look=look) > 2

    out: list[list[CaptionWord]] = []
    current: list[CaptionWord] = []
    for i, w in enumerate(words):
        if current and too_big([*current, w]):
            out.append(current)
            current = []
        current.append(w)
        nxt = words[i + 1] if i + 1 < len(words) else None
        bare = w.text.rstrip(CLOSERS)
        ends = bare.endswith((".", "?", "!"))
        comma = bare.endswith((",", ";", ":"))
        pause = nxt is not None and nxt.start - w.end > PAUSE
        if len(current) >= max_words or ends or pause or (comma and len(current) >= 2):
            out.append(current)
            current = []
    if current:
        out.append(current)
    return out


def states(
    words: Sequence[CaptionWord], clip_seconds: float, look: Look | None = None
) -> list[CaptionState]:
    """Every caption picture with its time span. Gaps between them show no caption."""
    groups = chunks(words, look)
    out: list[CaptionState] = []
    for g, group in enumerate(groups):
        following = groups[g + 1][0].start if g + 1 < len(groups) else None
        if following is not None and following - group[-1].end <= 0.6:
            group_end = following
        else:
            group_end = group[-1].end + LINGER
        group_end = min(group_end, clip_seconds)
        texts = tuple(w.text for w in group)
        for i, w in enumerate(group):
            start = max(0.0, w.start if i else min(w.start, group_end))
            end = group[i + 1].start if i + 1 < len(group) else group_end
            if end > start:
                out.append(CaptionState(texts, i, start, end))
    return out
