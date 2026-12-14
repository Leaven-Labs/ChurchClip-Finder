"""Where a clip starts and ends in the audio (ROADMAP 4.7). Never inside a word."""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np

from churchclips.segment import Sentence

SAMPLE_RATE = 16_000
LEAD_IN = 0.3
TAIL = 0.6
SHORT_PAUSE = 0.25
WINDOW = 0.010


def quietest_point(audio: np.ndarray, start: float, end: float) -> float:
    """The centre of the quietest 10 ms window between two times (seconds)."""
    lo, hi = int(start * SAMPLE_RATE), int(end * SAMPLE_RATE)
    step = max(1, int(WINDOW * SAMPLE_RATE))
    if hi - lo <= step:
        return (start + end) / 2
    segment = audio[lo:hi].astype(np.float64)
    frames = len(segment) // step
    energy = (segment[: frames * step].reshape(frames, step) ** 2).mean(axis=1)
    best = int(np.argmin(energy))
    return (lo + best * step + step / 2) / SAMPLE_RATE


def cut_points(
    sentences: Sequence[Sentence], first: int, last: int, audio: np.ndarray | None = None
) -> tuple[float, float]:
    """Cut times for sentences[first..last] (positions, inclusive).

    Start: the later of the middle of the pause before and the first word minus 0.3 s.
    End: the earlier of the middle of the pause after and the last word plus 0.6 s.
    When a pause is under 0.25 s and the audio is at hand, cut at its quietest point
    instead (M0: midpoint cuts in short pauses caught the next sentence's first sound).
    """
    a, b = sentences[first], sentences[last]
    if a.pause_before < SHORT_PAUSE and audio is not None:
        start = quietest_point(audio, a.start - a.pause_before, a.start)
    else:
        start = max(a.start - a.pause_before / 2, a.start - LEAD_IN)
    if b.pause_after < SHORT_PAUSE and audio is not None:
        end = quietest_point(audio, b.end, b.end + b.pause_after)
    else:
        end = min(b.end + b.pause_after / 2, b.end + TAIL)
    return max(0.0, min(start, a.start)), max(end, b.end)
