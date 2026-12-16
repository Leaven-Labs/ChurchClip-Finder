from __future__ import annotations

from itertools import pairwise

import numpy as np

from churchclips.transcribe.base import SAMPLE_RATE, Word
from churchclips.transcribe.repair import fill_gaps, find_gaps


def speech(seconds: float, *spans: tuple[float, float]) -> np.ndarray:
    frames = np.zeros(int(seconds * 100) + 1, dtype=bool)
    for a, b in spans:
        frames[round(a * 100) : round(b * 100)] = True
    return frames


def said(text: str, start: float, each: float = 0.5, probability: float = 0.9) -> list[Word]:
    return [
        Word(f" {w}", start + i * each, start + (i + 1) * each, probability)
        for i, w in enumerate(text.split())
    ]


SAMPLES = np.zeros(20 * SAMPLE_RATE, np.float32)
BEFORE = said("one two three four five", 0.0)  # 0.0 to 2.5
AFTER = said("eleven twelve thirteen fourteen fifteen", 6.0)  # 6.0 to 8.5
SPEECH = speech(20, (0.0, 8.5))


def test_ordinary_pauses_are_not_gaps() -> None:
    words = said("grace", 0.0) + said("abounds", 1.3)
    assert find_gaps(words, speech(2, (0.0, 1.8)), 0.0, 1.8) == []


def test_silence_without_words_is_not_a_gap() -> None:
    assert find_gaps(BEFORE + AFTER, speech(20, (0.0, 2.5), (6.0, 8.5)), 0.0, 20.0) == []


def test_finds_speech_between_words_at_the_ends_and_inside_a_long_word() -> None:
    [between] = find_gaps(BEFORE + AFTER, SPEECH, 0.0, 8.5)
    assert (between.start, between.end, between.speech) == (2.5, 6.0, 3.5)
    assert [g.start for g in find_gaps(AFTER, speech(20, (0.0, 12.0)), 0.0, 12.0)] == [0.0, 8.5]
    [stretched] = find_gaps([Word(" and", 1.0, 4.0)], speech(5, (1.0, 4.0)), 0.0, 5.0)
    assert (stretched.start, stretched.end) == (1.0, 4.0)


def test_fills_a_skipped_sentence_in_place() -> None:
    skipped = said("six seven eight nine ten", 2.5, each=0.7)
    pieces = []

    def again(piece: np.ndarray) -> list[Word]:
        pieces.append(len(piece))
        return BEFORE + skipped + AFTER

    words, filled, left = fill_gaps(BEFORE + AFTER, SAMPLES, again, 0.0, 8.5, SPEECH)
    assert words == BEFORE + skipped + AFTER
    assert (filled, left) == (1, 0)
    assert pieces == [int(8.5 * SAMPLE_RATE)]


def test_times_stay_on_the_sermon_timeline() -> None:
    lead = said("these are the first seven words here", 0.0, each=1.0)  # 0 to 7
    late = [Word(w.text, w.start + 20, w.end + 20, w.probability) for w in AFTER]  # 26 to 28.5
    early = [Word(w.text, w.start + 20, w.end + 20, w.probability) for w in BEFORE]  # 20 to 22.5
    frames = speech(40, (0.0, 7.0), (20.0, 28.5))
    samples = np.zeros(40 * SAMPLE_RATE, np.float32)

    def again(piece: np.ndarray) -> list[Word]:
        # The window runs from the end of the last untouched word (7.0 s).
        return [
            Word(w.text, w.start - 7, w.end - 7, w.probability)
            for w in early + said("six seven eight nine ten", 22.5, each=0.7) + late
        ]

    words, filled, _ = fill_gaps(lead + early + late, samples, again, 0.0, 28.5, frames)
    assert filled == 1
    assert words[: len(lead)] == lead
    assert abs(words[-1].end - 28.5) < 1e-6
    assert all(a.start <= b.start for a, b in pairwise(words))


def rejected(new: list[Word]) -> None:
    old = BEFORE + AFTER
    words, filled, left = fill_gaps(old, SAMPLES, lambda _: new, 0.0, 8.5, SPEECH)
    assert (words, filled, left) == (old, 0, 1)


def test_keeps_the_old_words_when_the_second_try_is_no_better() -> None:
    rejected([])  # a cough: nothing more to hear
    rejected(BEFORE + AFTER)
    rejected(said("something else entirely that he never said here at all today", 0.0, each=0.7))


def test_refuses_unlikely_or_impossibly_fast_words() -> None:
    rejected(BEFORE + said("thank you for watching this", 2.5, 0.7, probability=0.05) + AFTER)
    rejected(BEFORE + said("and so " * 40, 2.5, each=0.04) + AFTER)
