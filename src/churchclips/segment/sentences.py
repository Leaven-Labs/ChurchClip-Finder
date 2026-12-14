"""Words -> numbered sentences with pauses (ROADMAP 4.2).

- A sentence ends at a word ending in ``.``, ``?`` or ``!`` (closing quotes and brackets
  after it are allowed), except common abbreviations such as Mr. and St.
- A sentence longer than ``max_seconds`` is split at its longest internal pause of at
  least ``min_split_pause``, or failing that at the comma nearest its middle, and again
  until every piece fits or cannot be split.
- Very short sentences ("Amen.", "Right?") stay sentences of their own.

The text of a sentence is its words joined exactly as transcribed: nothing is reworded.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from churchclips.transcribe.base import Word

MAX_SECONDS = 20.0
MIN_SPLIT_PAUSE = 0.5

ABBREVIATIONS = frozenset(
    {"mr.", "mrs.", "ms.", "dr.", "st.", "jr.", "sr.", "rev.", "mt.", "vs.", "e.g.", "i.e."}
)
# Closing quotes and brackets that may follow end punctuation (curly quotes, guillemet).
_CLOSERS = "\"')]}\u201d\u2019\u00bb"
_ENDINGS = (".", "?", "!")


@dataclass(frozen=True)
class Sentence:
    index: int
    start: float
    end: float
    text: str
    pause_before: float
    """Silence before the first word: from the previous sentence, or from the audio's start."""
    pause_after: float
    """Silence after the last word: to the next sentence, or to the audio's end."""
    first_word: int
    """Index of the first word in the word list passed to ``split_sentences``."""
    last_word: int

    @property
    def duration(self) -> float:
        return self.end - self.start


def ends_sentence(text: str) -> bool:
    token = text.strip().rstrip(_CLOSERS)
    return token.endswith(_ENDINGS) and token.lower() not in ABBREVIATIONS


def _span(words: Sequence[Word], lo: int, hi: int) -> float:
    """Seconds from the start of word lo to the end of word hi (inclusive)."""
    return words[hi].end - words[lo].start


def _split_long(
    words: Sequence[Word], lo: int, hi: int, max_seconds: float, min_pause: float
) -> list[tuple[int, int]]:
    """Split words[lo..hi] (inclusive) into pieces of at most max_seconds where possible."""
    if hi <= lo or _span(words, lo, hi) <= max_seconds:
        return [(lo, hi)]
    # Longest pause after word i, for i in lo..hi-1. Ties go to the earliest.
    gaps = [(words[i + 1].start - words[i].end, i) for i in range(lo, hi)]
    pause, at = max(gaps, key=lambda g: (g[0], -g[1]))
    if pause < min_pause:
        commas = [i for i in range(lo, hi) if words[i].text.strip().rstrip(_CLOSERS).endswith(",")]
        if not commas:
            return [(lo, hi)]
        middle = (words[lo].start + words[hi].end) / 2
        at = min(commas, key=lambda i: abs(words[i].end - middle))
    return _split_long(words, lo, at, max_seconds, min_pause) + _split_long(
        words, at + 1, hi, max_seconds, min_pause
    )


def split_sentences(
    words: Sequence[Word],
    *,
    audio_seconds: float | None = None,
    max_seconds: float = MAX_SECONDS,
    min_split_pause: float = MIN_SPLIT_PAUSE,
) -> list[Sentence]:
    """Group a transcript's words into numbered sentences.

    ``audio_seconds`` is the length of the audio, for the last sentence's pause after. When
    it is not given, the last pause after is 0.
    """
    ranges: list[tuple[int, int]] = []
    start = 0
    for i, word in enumerate(words):
        if ends_sentence(word.text):
            ranges.append((start, i))
            start = i + 1
    if start < len(words):
        ranges.append((start, len(words) - 1))

    pieces = [
        p for lo, hi in ranges for p in _split_long(words, lo, hi, max_seconds, min_split_pause)
    ]

    sentences: list[Sentence] = []
    for n, (lo, hi) in enumerate(pieces):
        begin, finish = words[lo].start, words[hi].end
        before = begin - (words[pieces[n - 1][1]].end if n else 0.0)
        if n + 1 < len(pieces):
            after = words[pieces[n + 1][0]].start - finish
        else:
            after = (audio_seconds - finish) if audio_seconds is not None else 0.0
        sentences.append(
            Sentence(
                index=n,
                start=begin,
                end=finish,
                text="".join(w.text for w in words[lo : hi + 1]).strip(),
                pause_before=round(max(0.0, before), 3),
                pause_after=round(max(0.0, after), 3),
                first_word=lo,
                last_word=hi,
            )
        )
    return sentences


def format_timecode(seconds: float) -> str:
    """Seconds as ``HH:MM:SS.s``, e.g. 3725.46 -> ``01:02:05.5``."""
    tenths = round(max(0.0, seconds) * 10)
    hours, rest = divmod(tenths, 36_000)
    minutes, rest = divmod(rest, 600)
    secs, tenth = divmod(rest, 10)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}.{tenth}"


def parse_timecode(value: str | float | int) -> float:
    """``HH:MM:SS(.s)``, ``MM:SS(.s)`` or plain seconds -> seconds.

    Raises ValueError for anything else, including minutes or seconds of 60 or more
    after a colon.
    """
    if isinstance(value, bool):
        raise ValueError(f"not a time: {value!r}")
    if isinstance(value, int | float):
        seconds = float(value)
    else:
        parts = value.strip().split(":")
        if not 1 <= len(parts) <= 3 or any(not p.strip() for p in parts):
            raise ValueError(f"not a time: {value!r} (use HH:MM:SS.s, MM:SS.s or seconds)")
        try:
            numbers = [float(p) for p in parts]
        except ValueError:
            raise ValueError(
                f"not a time: {value!r} (use HH:MM:SS.s, MM:SS.s or seconds)"
            ) from None
        if any(n >= 60 for n in numbers[1:]) or (len(parts) == 3 and numbers[1] != int(numbers[1])):
            raise ValueError(f"not a time: {value!r} (minutes and seconds must be under 60)")
        seconds = 0.0
        for n in numbers:
            seconds = seconds * 60 + n
    if seconds < 0 or seconds != seconds:  # negative or NaN
        raise ValueError(f"not a time: {value!r}")
    return seconds
