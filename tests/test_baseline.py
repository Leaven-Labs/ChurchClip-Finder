from __future__ import annotations

from itertools import pairwise

import pytest

from churchclips.eval import BaselineFinder
from tests.helpers import evenly, make_sentences


def test_eight_evenly_spread_windows_near_30_seconds() -> None:
    sentences = evenly(220)  # 220 x 5.5 s ~ 20 minutes
    windows = BaselineFinder().find(sentences, shown=8)
    assert len(windows) == 8
    starts = {s.start: s.index for s in sentences}
    ends = {s.end: s.index for s in sentences}
    span = sentences[-1].end - sentences[0].start
    for k, w in enumerate(windows):
        # Sentence-aligned.
        assert starts[w.start] == w.start_sentence
        assert ends[w.end] == w.end_sentence
        assert w.duration == pytest.approx(32.5)  # 6 sentences; 5 would be 27 s
        # Starts at its anchor, within one sentence.
        assert 0 <= w.start - k * span / 8 < 5.5
        assert w.text.startswith(f"Sentence {w.start_sentence}.")
    for a, b in pairwise(windows):
        assert b.start_sentence > a.end_sentence


def test_windows_never_pass_the_maximum() -> None:
    sentences = evenly(100, length=14.0, gap=0.2)
    for w in BaselineFinder(target_seconds=30, max_seconds=45).find(sentences, shown=8):
        assert w.duration <= 45


def test_a_single_long_sentence_is_still_a_window() -> None:
    sentences = make_sentences([(0, 50), (51, 55), (56, 60)])
    windows = BaselineFinder().find(sentences, shown=1)
    assert [(w.start_sentence, w.end_sentence) for w in windows] == [(0, 0)]


def test_short_sermon_gives_fewer_windows_without_overlap() -> None:
    sentences = evenly(12)  # about a minute
    windows = BaselineFinder().find(sentences, shown=8)
    assert 1 <= len(windows) < 8
    covered = [i for w in windows for i in range(w.start_sentence, w.end_sentence + 1)]
    assert len(covered) == len(set(covered))


def test_empty() -> None:
    assert BaselineFinder().find([], shown=8) == []
