"""Find speech the transcript has no words for, and transcribe just those spots again.

Every Whisper setup tried so far, the beam-search CPU one included, now and then skips a
sentence or more. A skipped passage leaves a mark that does not depend on the engine:
voice-activity detection hears speech where no word lies, or one word is stretched over
far more speech than a word can hold. Each such spot is transcribed again on its own, with
a little context on both sides, and the new words are kept only when they cover the missing
speech and still contain the words that were already there.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from difflib import SequenceMatcher

import numpy as np

from churchclips.transcribe.base import SAMPLE_RATE, Word

log = logging.getLogger(__name__)

FRAMES_PER_SECOND = 100
MIN_UNCOVERED_SECONDS = 0.9
"""Speech without words, between two words. Ordinary pauses measure up to about 0.8 s,
because voice-activity detection hears breaths and word endings too."""
MIN_LONG_WORD_SECONDS = 1.5
"""Speech inside one word. Slowly spoken words measure up to about 1.4 s."""
CONTEXT_SECONDS = (4.0, 8.0)
"""Context on each side of a spot: the second try starts elsewhere, so it can go differently."""
MIN_PROBABILITY = 0.5
"""Mean probability of the words filling a gap; text made up over noise scores lower."""
MAX_WORDS_PER_SECOND = 6.0


@dataclass(frozen=True)
class Gap:
    start: float
    end: float
    speech: float
    """Seconds of speech in the gap."""


def speech_frames(samples: np.ndarray) -> np.ndarray:
    """True for each 10 ms with speech, by Silero VAD."""
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    frames = np.zeros(len(samples) * FRAMES_PER_SECOND // SAMPLE_RATE + 1, dtype=bool)
    options = VadOptions(min_silence_duration_ms=160, speech_pad_ms=0)
    step = SAMPLE_RATE // FRAMES_PER_SECOND
    for chunk in get_speech_timestamps(samples, options):
        frames[chunk["start"] // step : chunk["end"] // step] = True
    return frames


def _speech(frames: np.ndarray, start: float, end: float) -> float:
    a, b = round(start * FRAMES_PER_SECOND), round(end * FRAMES_PER_SECOND)
    return float(frames[max(0, a) : max(0, b)].sum()) / FRAMES_PER_SECOND


def find_gaps(words: Sequence[Word], frames: np.ndarray, start: float, end: float) -> list[Gap]:
    """Places between ``start`` and ``end`` where speech has no words."""
    gaps = []
    at = start
    for word in words:
        if (speech := _speech(frames, at, word.start)) >= MIN_UNCOVERED_SECONDS:
            gaps.append(Gap(at, word.start, speech))
        if (speech := _speech(frames, word.start, word.end)) >= MIN_LONG_WORD_SECONDS:
            gaps.append(Gap(word.start, word.end, speech))
        at = max(at, word.end)
    if (speech := _speech(frames, at, end)) >= MIN_UNCOVERED_SECONDS:
        gaps.append(Gap(at, end, speech))
    return gaps


def _norm(words: Sequence[Word]) -> list[str]:
    return [t for w in words if (t := re.sub(r"[^\w']", "", w.text.lower()))]


def _kept_share(old: Sequence[Word], new: Sequence[Word]) -> float:
    a, b = _norm(old), _norm(new)
    if not a:
        return 1.0
    blocks = SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks()
    return sum(block.size for block in blocks) / len(a)


def _is_better(
    old: Sequence[Word],
    new: Sequence[Word],
    gap: Gap,
    frames: np.ndarray,
    start: float,
    end: float,
) -> bool:
    if len(_norm(new)) <= len(_norm(old)) or _kept_share(old, new) < 0.8:
        return False
    if len(new) > MAX_WORDS_PER_SECOND * (end - start):
        return False
    # Only the words in the gap: the good ones around it would hide made-up text.
    probabilities = [
        w.probability
        for w in new
        if w.probability is not None and w.start < gap.end and w.end > gap.start
    ]
    if probabilities and sum(probabilities) / len(probabilities) < MIN_PROBABILITY:
        return False
    before = sum(g.speech for g in find_gaps(old, frames, start, end))
    after = sum(g.speech for g in find_gaps(new, frames, start, end))
    return after < before


def fill_gaps(
    words: Sequence[Word],
    samples: np.ndarray,
    transcribe: Callable[[np.ndarray], list[Word]],
    start: float,
    end: float,
    frames: np.ndarray | None = None,
) -> tuple[list[Word], int, int]:
    """The words with skipped passages filled in, how many were filled, and how many
    spots still have speech without words (a cough or laughter, most often).

    ``transcribe`` gets a piece of the samples and returns words timed from its start.
    """
    if frames is None:
        frames = speech_frames(samples)
    result = list(words)
    filled = left = 0
    for gap in find_gaps(words, frames, start, end):
        for context in CONTEXT_SECONDS:
            # Whole words only: grow the window to the edges of the words it touches.
            inside = [
                i
                for i, w in enumerate(result)
                if w.end > gap.start - context and w.start < gap.end + context
            ]
            first, last = (inside[0], inside[-1] + 1) if inside else (0, 0)
            if not inside:
                first = last = sum(w.end <= gap.start for w in result)
            window_start = result[first - 1].end if first > 0 else start
            window_end = result[last].start if last < len(result) else end
            piece = samples[int(window_start * SAMPLE_RATE) : int(window_end * SAMPLE_RATE)]
            new = [
                replace(w, start=w.start + window_start, end=min(w.end + window_start, window_end))
                for w in transcribe(piece)
                if w.start + window_start < window_end
            ]
            if _is_better(result[first:last], new, gap, frames, window_start, window_end):
                log.info("Filled in skipped speech at %.1f s (%.1f s)", gap.start, gap.speech)
                result[first:last] = new
                filled += 1
                break
        else:
            left += 1
    return result, filled, left
